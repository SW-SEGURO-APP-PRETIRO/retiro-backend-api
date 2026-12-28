"""Perfiles que piden otros servicios por `/internos/`. Aquí no hay JWT: no actúa una persona.

`ms-auth` crea por esta vía al primer administrador de un plantel y a los administradores del
sistema, y consulta el rol de una cuenta antes de emitir su token. Para el `ADMIN_SISTEMA` (BE-1.10)
busca membresías y sustituye a un administrador escolar.
"""
import logging

from django.db import IntegrityError, transaction
from django.db.models import QuerySet

from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import (
    ConflictoMembresia,
    Estado,
    PerfilNoEncontrado,
    Rol,
    dar_de_baja,
    exigir_rol_unico,
)
from shared.event_bus import publicar_evento_auditoria

ADMIN_SISTEMA = "ADMIN_SISTEMA"
EVENTO_SUSTITUIDO = "administrador.sustituido"

logger = logging.getLogger(__name__)


def contexto(usuario_id: int) -> tuple[PerfilPersona, list[MembresiaInstitucion]]:
    """Perfil y membresías activas. Quien solo tiene inactivas recibe una lista vacía."""
    perfil = PerfilPersona.objects.filter(usuario_id=usuario_id).first()
    if perfil is None:
        raise PerfilNoEncontrado("La cuenta no tiene un perfil registrado.")
    return perfil, list(MembresiaInstitucion.objects.filter(usuario_id=usuario_id, estado=Estado.ACTIVA))


def padre_en_plantel(perfil_id: int, institucion_id: int) -> PerfilPersona:
    """Perfil de un `PADRE` activo en el plantel, para que `ms-cuidadores` cree su pase de titular (#28).

    Si el perfil no existe o no es padre activo de ese plantel, la misma respuesta: no se revela cuál.
    """
    perfil = PerfilPersona.objects.filter(pk=perfil_id).first()
    if perfil is None or not MembresiaInstitucion.objects.filter(
        usuario_id=perfil.usuario_id, institucion_id=institucion_id, rol=Rol.PADRE, estado=Estado.ACTIVA
    ).exists():
        raise PerfilNoEncontrado("El perfil no es un padre activo de ese plantel.")
    return perfil


def crear_perfil(*, usuario_id: int, institucion_id: int | None, rol: str, **persona) -> PerfilPersona:
    """Guarda perfil y membresía, o nada. Repetirla con la misma cuenta, cédula y rol no duplica."""
    try:
        with transaction.atomic():
            perfil = _crear_perfil(usuario_id, institucion_id, rol, persona)
    except IntegrityError as exc:
        # Sin el texto del error: puede citar la cédula.
        logger.warning("Perfil no creado: choque con otra fila. cuenta=%s", usuario_id)
        # Dos peticiones a la vez: la base solo aceptó una. Quien repita ya verá la fila guardada.
        raise ConflictoMembresia("La cuenta o la cédula ya están registradas.") from exc
    logger.info("Perfil guardado. cuenta=%s rol=%s institucion=%s", usuario_id, rol, institucion_id)
    return perfil


def _crear_perfil(usuario_id: int, institucion_id: int | None, rol: str, persona: dict) -> PerfilPersona:
    perfil = PerfilPersona.objects.select_for_update().filter(usuario_id=usuario_id).first()
    if perfil is None:
        perfil = PerfilPersona(usuario_id=usuario_id, **persona)
        perfil.full_clean(validate_unique=False, validate_constraints=False)
        perfil.save()
    elif perfil.cedula != persona["cedula"]:
        raise ConflictoMembresia("La cuenta ya tiene otra cédula.")

    membresias = MembresiaInstitucion.objects.filter(usuario_id=usuario_id)
    if rol == ADMIN_SISTEMA:
        # Es un rol global: `db_auth` lo marca y aquí solo queda el perfil.
        if membresias.exists():
            raise ConflictoMembresia("La cuenta ya tiene un rol en un plantel.")
        return perfil

    if not membresias.filter(institucion_id=institucion_id, rol=rol, estado=Estado.ACTIVA).exists():
        if membresias.exists():
            raise ConflictoMembresia("La cuenta ya tiene otra membresía.")
        MembresiaInstitucion.objects.create(usuario_id=usuario_id, institucion_id=institucion_id, rol=rol)
    return perfil


@transaction.atomic
def eliminar_perfil(usuario_id: int) -> None:
    """Deshace `crear_perfil` cuando la postulación falla o se rechaza: la cédula queda libre."""
    perfil = PerfilPersona.objects.select_for_update().filter(usuario_id=usuario_id).first()
    if perfil is None:
        raise PerfilNoEncontrado("La cuenta no tiene un perfil registrado.")
    membresias = MembresiaInstitucion.objects.filter(usuario_id=usuario_id)
    # Solo se deshace un alta de administrador: nunca se borra a un padre, guardia o cuidador.
    if membresias.exclude(rol=Rol.ADMIN_ESCOLAR).exists():
        raise ConflictoMembresia("La cuenta tiene un rol que no se creó por esta vía.")
    membresias.delete()
    perfil.delete()
    logger.info("Perfil eliminado. cuenta=%s", usuario_id)


def buscar_membresias(
    *, rol: str | None = None, institucion_id: int | None = None, usuario_ids: list[int] | None = None,
    estado: str | None = None,
) -> QuerySet[MembresiaInstitucion]:
    """Para `GET /api/v1/auth/cuentas/` del `ADMIN_SISTEMA`. Sin datos personales: solo ids, rol y estado."""
    membresias = MembresiaInstitucion.objects.order_by("pk")
    if rol is not None:
        membresias = membresias.filter(rol=rol)
    if institucion_id is not None:
        membresias = membresias.filter(institucion_id=institucion_id)
    if usuario_ids is not None:
        membresias = membresias.filter(usuario_id__in=usuario_ids)
    if estado is not None:
        membresias = membresias.filter(estado=estado)
    return membresias


@transaction.atomic
def sustituir_administrador(
    *, institucion_id: int, anterior_usuario_id: int, nuevo_usuario_id: int, actor_id: int,
    ip_origen: str | None = None,
) -> tuple[MembresiaInstitucion, MembresiaInstitucion]:
    """Activa al nuevo administrador escolar y da de baja al anterior, o nada (BE-1.10).

    El nuevo ya debe tener perfil y un rol de plantel: lo crea `ms-auth` con `perfiles/`, que ya lo deja
    activo, o es una cuenta que tuvo el rol y se reactiva. Un perfil sin ninguna membresía es de un
    `ADMIN_SISTEMA`: no recibe un plantel. La baja del anterior deja los mismos
    avisos que `desactivar/`: `ms-auth` cierra sus sesiones. Devuelve `(nueva, anterior)`.
    """
    if anterior_usuario_id == nuevo_usuario_id:
        raise ConflictoMembresia("El plantel quedaría sin un administrador escolar activo.")
    # Mismo orden de bloqueo que `services._autorizar`: primero los administradores activos.
    activos = list(
        MembresiaInstitucion.objects.select_for_update()
        .filter(institucion_id=institucion_id, rol=Rol.ADMIN_ESCOLAR, estado=Estado.ACTIVA)
        .order_by("pk")
    )
    anterior = next((m for m in activos if m.usuario_id == anterior_usuario_id), None)
    if anterior is None:
        raise ConflictoMembresia("La cuenta anterior no es un administrador escolar activo del plantel.")

    if not PerfilPersona.objects.select_for_update().filter(usuario_id=nuevo_usuario_id).exists():
        raise PerfilNoEncontrado("La cuenta nueva no tiene un perfil registrado.")
    if not MembresiaInstitucion.objects.filter(usuario_id=nuevo_usuario_id).exists():
        # Los perfiles de padres, guardias, cuidadores y administradores escolares nacen con su
        # membresía. Sin ninguna, es un `ADMIN_SISTEMA`: dos roles en una cuenta rompen el login.
        raise ConflictoMembresia("La cuenta nueva no tiene un rol de plantel.")
    exigir_rol_unico(nuevo_usuario_id, institucion_id, Rol.ADMIN_ESCOLAR)
    nueva = MembresiaInstitucion.objects.select_for_update().filter(
        usuario_id=nuevo_usuario_id, institucion_id=institucion_id, rol=Rol.ADMIN_ESCOLAR
    ).first()
    if nueva is None:
        # Tenía otro rol en este plantel, ya inactivo: `exigir_rol_unico` descartó uno activo.
        nueva = MembresiaInstitucion.objects.create(
            usuario_id=nuevo_usuario_id, institucion_id=institucion_id, rol=Rol.ADMIN_ESCOLAR
        )
    elif nueva.estado != Estado.ACTIVA:
        nueva.estado = Estado.ACTIVA
        nueva.save(update_fields=["estado"])

    dar_de_baja(anterior, actor_id=actor_id, ip_origen=ip_origen)
    evento = {
        "institucion_id": institucion_id,
        "actor_id": actor_id,
        "ip_origen": ip_origen,
        "detalle": {
            "anterior_usuario_id": anterior_usuario_id,
            "nuevo_usuario_id": nuevo_usuario_id,
            "membresia_anterior_id": anterior.pk,
            "membresia_nueva_id": nueva.pk,
        },
    }
    transaction.on_commit(
        lambda: publicar_evento_auditoria(categoria="OPERATIVA", tipo=EVENTO_SUSTITUIDO, **evento)
    )
    logger.info(
        "Administrador sustituido. institucion=%s anterior=%s nuevo=%s",
        institucion_id, anterior_usuario_id, nuevo_usuario_id,
    )
    return nueva, anterior
