"""Personas que no pueden retirar a un estudiante (BE-2.6).

El colegio registra el impedimento por estudiante y cédula; por ejemplo, una medida cautelar.
Mientras esté activo:
- no se puede solicitar, crear ni aprobar una autorización para esa persona y ese estudiante,
  ni crear el pase del propio padre si es él;
- la verificación que consulta ms-retiros responde que no puede retirar, aunque la autorización
  siga aprobada. Así un pase ya emitido tampoco se valida.

No cambia el estado de las autorizaciones: al levantar el bloqueo vuelven a valer.
"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.utils import timezone

from cuidadores.models import PersonaBloqueada
from cuidadores.services import PermisoDenegado, exigir
from shared.event_bus import publicar_evento_auditoria


class BloqueoNoEncontrado(Exception):
    """No existe en el plantel del actor."""


class BloqueoDuplicado(Exception):
    """Ya hay un bloqueo activo para esa persona y ese estudiante."""


class BloqueoInactivo(Exception):
    """El bloqueo ya fue levantado."""


def esta_bloqueada(institucion_id: int, estudiante_id: int, cedula: str) -> bool:
    return PersonaBloqueada.objects.filter(
        institucion_id=institucion_id, estudiante_id=estudiante_id, cedula=cedula, activa=True
    ).exists()


def bloqueo_activo() -> Exists:
    """Para anotar autorizaciones: ¿su cuidador está bloqueado para ese estudiante?"""
    return Exists(
        PersonaBloqueada.objects.filter(
            institucion_id=OuterRef("institucion_id"),
            estudiante_id=OuterRef("estudiante_id"),
            cedula=OuterRef("cuidador__cedula"),
            activa=True,
        )
    )


def visibles(actor) -> QuerySet[PersonaBloqueada]:
    """Solo el colegio los consulta. Leer no exige `step_up`."""
    if actor.rol != "ADMIN_ESCOLAR" or not actor.institucion_id:
        raise PermisoDenegado("Su rol no permite consultar personas bloqueadas.")
    return PersonaBloqueada.objects.filter(institucion_id=actor.institucion_id)


def obtener(actor, bloqueo_id: int) -> PersonaBloqueada:
    bloqueo = visibles(actor).filter(pk=bloqueo_id).first()
    if bloqueo is None:
        raise BloqueoNoEncontrado("El bloqueo no existe.")
    return bloqueo


def bloquear(actor, *, estudiante_id: int, cedula: str, motivo: str, ip_origen: str | None = None) -> PersonaBloqueada:
    """El colegio impide que una persona retire a un estudiante."""
    exigir(actor, "ADMIN_ESCOLAR")
    bloqueo = PersonaBloqueada(
        institucion_id=actor.institucion_id,
        estudiante_id=estudiante_id,
        cedula=(cedula or "").strip(),
        motivo=(motivo or "").strip(),
        registrada_por_id=int(actor.id),
    )
    if not bloqueo.motivo:
        raise ValidationError({"motivo": "Indique el motivo."})
    bloqueo.full_clean(validate_unique=False, validate_constraints=False)
    try:
        with transaction.atomic():
            bloqueo.save()
            _auditar(bloqueo, "persona.bloqueada", actor, ip_origen)
    except IntegrityError as exc:
        if esta_bloqueada(bloqueo.institucion_id, estudiante_id, bloqueo.cedula):
            raise BloqueoDuplicado("Esa persona ya está bloqueada para el estudiante.") from exc
        raise
    return bloqueo


@transaction.atomic
def levantar(actor, bloqueo_id: int, *, ip_origen: str | None = None) -> PersonaBloqueada:
    """El colegio retira el impedimento. La fila se conserva como historial."""
    exigir(actor, "ADMIN_ESCOLAR")
    bloqueo = visibles(actor).select_for_update().filter(pk=bloqueo_id).first()
    if bloqueo is None:
        raise BloqueoNoEncontrado("El bloqueo no existe.")
    if not bloqueo.activa:
        raise BloqueoInactivo("El bloqueo ya fue levantado.")
    bloqueo.activa = False
    bloqueo.save(update_fields=["activa"])
    _auditar(bloqueo, "persona.desbloqueada", actor, ip_origen)
    return bloqueo


def _auditar(bloqueo: PersonaBloqueada, tipo: str, actor, ip_origen: str | None) -> None:
    # Sin cédula ni motivo: la bitácora guarda identificadores, no datos personales.
    datos = {
        "institucion_id": bloqueo.institucion_id,
        "categoria": "OPERATIVA",
        "tipo": tipo,
        "actor_id": int(actor.id),
        "ip_origen": ip_origen,
        "detalle": {"bloqueo_id": bloqueo.pk, "estudiante_id": bloqueo.estudiante_id, "en": timezone.now().isoformat()},
    }
    transaction.on_commit(lambda: publicar_evento_auditoria(**datos))
