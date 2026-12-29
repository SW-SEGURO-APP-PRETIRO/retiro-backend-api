"""Consultas y reglas de alta, baja y reactivación de membresías (BE-1.4).

El plantel sale siempre de `actor.institucion_id`, que viene del JWT. Ninguna función
recibe un `institucion_id`: así el cuerpo de una petición no puede cambiarlo.
"""
from datetime import time

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, IntegerField, QuerySet, Value, When
from django.utils import timezone

from identidades import avisos
from identidades.models import MembresiaInstitucion, PerfilPersona
from shared.event_bus import publicar_evento_auditoria
from shared.marcas_pase import anotar_sin_tumbar

Rol = MembresiaInstitucion.Rol
Estado = MembresiaInstitucion.Estado

EVENTO_DESACTIVADA = "membresia.desactivada"


class PermisoDenegado(Exception):
    """El actor no puede administrar membresías de este plantel."""


class ReautenticacionRequerida(PermisoDenegado):
    """Falta `step_up: true` en el token."""


class MembresiaNoEncontrada(Exception):
    """No existe en el plantel del actor. No se revela si existe en otro."""


class PerfilNoEncontrado(Exception):
    """La cuenta no tiene perfil."""


class ConflictoMembresia(Exception):
    """La operación choca con el estado actual de la membresía o del plantel."""


def listar_membresias(actor, **filtros) -> QuerySet[MembresiaInstitucion]:
    _exigir_activo(actor, _administradores_activos(actor))
    return MembresiaInstitucion.objects.filter(institucion_id=actor.institucion_id, **filtros).order_by("pk")


def obtener_membresia(actor, membresia_id: int) -> MembresiaInstitucion:
    _exigir_activo(actor, _administradores_activos(actor))
    return _del_plantel(actor, membresia_id, MembresiaInstitucion.objects)


def con_perfiles(membresias: list[MembresiaInstitucion]) -> list[MembresiaInstitucion]:
    """Asigna `perfil` a cada membresía con una sola consulta: no hay clave foránea entre ambas."""
    perfiles = PerfilPersona.objects.in_bulk([m.usuario_id for m in membresias], field_name="usuario_id")
    for membresia in membresias:
        membresia.perfil = perfiles.get(membresia.usuario_id)
    return membresias


def perfil_en_plantel(actor, perfil_id: int) -> PerfilPersona:
    """Un perfil y su membresía en el plantel del token. `ms-estudiantes` lo usa al vincular a un padre.

    Solo para un administrador escolar activo. Si la cuenta no tiene membresía en ese plantel,
    responde como si el perfil no existiera: no se revela que pertenece a otro colegio.
    Si tuvo varias, trae la activa; si ninguna lo está, la más reciente.
    """
    _exigir_activo(actor, _administradores_activos(actor))
    perfil = PerfilPersona.objects.filter(pk=perfil_id).first()
    membresia = None
    if perfil is not None:
        membresia = (
            MembresiaInstitucion.objects.filter(usuario_id=perfil.usuario_id, institucion_id=actor.institucion_id)
            .order_by(
                Case(When(estado=Estado.ACTIVA, then=Value(0)), default=Value(1), output_field=IntegerField()),
                "-pk",
            )
            .first()
        )
    if membresia is None:
        raise PerfilNoEncontrado("El perfil no existe en el plantel.")
    perfil.membresia = membresia
    return perfil


def mi_perfil(actor) -> PerfilPersona | None:
    """Perfil del propio actor, con la membresía activa que corresponde a su token."""
    perfil = PerfilPersona.objects.filter(usuario_id=actor.id).first()
    if perfil is not None:
        perfil.membresia = MembresiaInstitucion.objects.filter(
            usuario_id=actor.id, institucion_id=actor.institucion_id, rol=actor.rol, estado=Estado.ACTIVA
        ).first()
    return perfil


@transaction.atomic
def alta_membresia(
    actor,
    *,
    usuario_id: int,
    rol: str,
    puerta_id: int | None = None,
    hora_inicio: time | None = None,
    hora_fin: time | None = None,
    dias_semana: list[int] | None = None,
) -> MembresiaInstitucion:
    _autorizar(actor)
    membresia = MembresiaInstitucion(
        usuario_id=usuario_id,
        institucion_id=actor.institucion_id,
        rol=rol,
        puerta_id=puerta_id,
        hora_inicio=hora_inicio,
        hora_fin=hora_fin,
        dias_semana=",".join(str(dia) for dia in sorted(dias_semana or [])),
    )
    # La unicidad se comprueba aparte para responder conflicto y no datos inválidos.
    membresia.full_clean(validate_unique=False, validate_constraints=False)
    _exigir_perfil(membresia)

    existente = _membresia_existente(usuario_id, actor.institucion_id, rol)
    if existente is not None:
        if existente.estado == Estado.INACTIVA:
            raise ConflictoMembresia("La membresía ya existe y está inactiva: hay que reactivarla.")
        raise ConflictoMembresia("La cuenta ya tiene ese rol en el plantel.")
    exigir_rol_unico(usuario_id, actor.institucion_id, rol)
    try:
        with transaction.atomic():
            membresia.save()
    except IntegrityError as exc:
        # Solo es conflicto si otra petición creó la misma membresía después de la consulta
        # anterior. Cualquier otra violación de la base no se disfraza de 409.
        if MembresiaInstitucion.objects.filter(
            usuario_id=usuario_id, institucion_id=actor.institucion_id, rol=rol
        ).exists():
            raise ConflictoMembresia("La cuenta ya tiene ese rol en el plantel.") from exc
        raise
    return membresia


@transaction.atomic
def desactivar_membresia(actor, membresia_id: int, *, ip_origen: str | None = None) -> MembresiaInstitucion:
    """Da de baja la membresía y avisa con `membresia.desactivada`.

    - `auth.revocaciones` y `retiros.revocaciones`: el aviso se guarda en la misma transacción y
      sale al confirmarla. Si RabbitMQ falla, la baja se mantiene y `enviar_avisos` lo reintenta.
    - `audit.events`: sale al confirmar. Si RabbitMQ falla, queda solo en el log.
    """
    administradores = _autorizar(actor)
    membresia = _del_plantel(actor, membresia_id, MembresiaInstitucion.objects.select_for_update())
    if membresia.estado == Estado.INACTIVA:
        raise ConflictoMembresia("La membresía ya está inactiva.")
    if membresia.rol == Rol.ADMIN_ESCOLAR and len(administradores) == 1:
        raise ConflictoMembresia("El plantel no puede quedarse sin un administrador escolar activo.")
    dar_de_baja(membresia, actor_id=int(actor.id), ip_origen=ip_origen)
    return membresia


def dar_de_baja(membresia: MembresiaInstitucion, *, actor_id: int, ip_origen: str | None = None) -> None:
    """Desactiva una membresía ya bloqueada y deja los avisos. Quien llama abre la transacción.

    También la usa la sustitución de administradores que pide `ms-auth` (`internos.py`).
    """
    membresia.estado = Estado.INACTIVA
    membresia.save(update_fields=["estado"])
    perfil_id = PerfilPersona.objects.filter(usuario_id=membresia.usuario_id).values_list("pk", flat=True).first()
    ocurrido = timezone.now()
    usuario_id, institucion_id = int(membresia.usuario_id), int(membresia.institucion_id)
    # Va antes que la auditoría: al confirmar se envía primero. Solo ids, y como números:
    # `ms-auth` aparta el aviso si `usuario_id` llega como texto.
    avisos.encolar(
        {
            "tipo": EVENTO_DESACTIVADA,
            "ocurrido_en": ocurrido.isoformat(),
            "institucion_id": institucion_id,
            "actor_id": actor_id,
            "membresia_id": membresia.pk,
            "usuario_id": usuario_id,
            "perfil_id": perfil_id,
            "rol": membresia.rol,
        }
    )
    # La puerta de ms-retiros mira esta marca aunque RabbitMQ no haya entregado el aviso.
    transaction.on_commit(lambda: anotar_sin_tumbar(usuario_id, institucion_id, ocurrido))
    evento = {
        "institucion_id": membresia.institucion_id,
        "actor_id": actor_id,
        "ip_origen": ip_origen,
        "detalle": {"membresia_id": membresia.pk, "usuario_id": membresia.usuario_id, "rol": membresia.rol},
    }
    # Solo si la baja queda guardada. Si RabbitMQ falla, la baja se mantiene y el error
    # queda en el log: la membresía ya no autoriza nada en este servicio.
    transaction.on_commit(
        lambda: publicar_evento_auditoria(categoria="OPERATIVA", tipo=EVENTO_DESACTIVADA, **evento)
    )


@transaction.atomic
def reactivar_membresia(actor, membresia_id: int) -> MembresiaInstitucion:
    _autorizar(actor)
    membresia = _del_plantel(actor, membresia_id, MembresiaInstitucion.objects.select_for_update())
    if membresia.estado == Estado.ACTIVA:
        raise ConflictoMembresia("La membresía ya está activa.")
    _exigir_perfil(membresia)
    exigir_rol_unico(membresia.usuario_id, membresia.institucion_id, membresia.rol)
    membresia.estado = Estado.ACTIVA
    membresia.save(update_fields=["estado"])
    return membresia


def exigir_rol_unico(usuario_id: int, institucion_id: int, rol: str) -> None:
    """Una cuenta, un rol: `ms-auth` no deja ingresar a quien tiene dos membresías activas.

    Quien llama ya bloqueó la fila del perfil, así que dos altas simultáneas pasan de una en una.
    """
    otras = MembresiaInstitucion.objects.filter(usuario_id=usuario_id, estado=Estado.ACTIVA)
    if otras.exclude(institucion_id=institucion_id, rol=rol).exists():
        # No dice en qué plantel: puede ser otro.
        raise ConflictoMembresia("La cuenta ya tiene un rol activo. Use otra cuenta, con otro correo.")


def _membresia_existente(usuario_id: int, institucion_id: int, rol: str) -> MembresiaInstitucion | None:
    return MembresiaInstitucion.objects.filter(usuario_id=usuario_id, institucion_id=institucion_id, rol=rol).first()


def _autorizar(actor) -> list[MembresiaInstitucion]:
    """Exige un administrador escolar activo con step_up. Devuelve los activos del plantel.

    Bloquea esas filas hasta el fin de la transacción: dos administradores que se
    desactivan entre sí al mismo tiempo pasan de uno en uno, y el segundo ya ve el cambio.
    También descarta a quien fue desactivado y conserva un access todavía vigente.
    """
    activos = _administradores_activos(actor)
    if actor.step_up is not True:
        raise ReautenticacionRequerida("La operación exige reautenticación.")
    administradores = list(activos.select_for_update().order_by("pk"))
    _exigir_activo(actor, administradores)
    return administradores


def _administradores_activos(actor) -> QuerySet[MembresiaInstitucion]:
    if actor.rol != Rol.ADMIN_ESCOLAR or not actor.institucion_id:
        raise PermisoDenegado("Solo un administrador escolar gestiona membresías.")
    return MembresiaInstitucion.objects.filter(
        institucion_id=actor.institucion_id, rol=Rol.ADMIN_ESCOLAR, estado=Estado.ACTIVA
    )


def _exigir_activo(actor, administradores) -> None:
    # `sub` es texto en el JWT y `usuario_id` es entero en la tabla.
    if str(actor.id) not in {str(admin.usuario_id) for admin in administradores}:
        raise PermisoDenegado("El administrador escolar no está activo en el plantel.")


def _del_plantel(actor, membresia_id: int, consulta) -> MembresiaInstitucion:
    try:
        return consulta.get(pk=membresia_id, institucion_id=actor.institucion_id)
    except MembresiaInstitucion.DoesNotExist as exc:
        raise MembresiaNoEncontrada("La membresía no existe en el plantel.") from exc


def _exigir_perfil(membresia: MembresiaInstitucion) -> None:
    """También bloquea el perfil hasta el fin de la transacción: ver `exigir_rol_unico`."""
    perfil = PerfilPersona.objects.select_for_update().filter(usuario_id=membresia.usuario_id).first()
    if perfil is None:
        raise ValidationError({"usuario_id": "La cuenta no tiene un perfil registrado."})
    if membresia.rol == Rol.PADRE and not perfil.foto_documento_key:
        raise ValidationError({"foto_documento_key": "La foto del documento es obligatoria para PADRE."})
