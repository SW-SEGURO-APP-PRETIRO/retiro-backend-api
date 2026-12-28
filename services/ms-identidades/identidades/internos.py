"""Perfiles que piden otros servicios por `/internos/`. Aquí no hay JWT: no actúa una persona.

`ms-auth` crea por esta vía al primer administrador de un plantel y a los administradores del
sistema, y consulta el rol de una cuenta antes de emitir su token.
"""
import logging

from django.db import IntegrityError, transaction

from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import (
    ConflictoMembresia,
    Estado,
    PerfilNoEncontrado,
    Rol,
)

ADMIN_SISTEMA = "ADMIN_SISTEMA"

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
