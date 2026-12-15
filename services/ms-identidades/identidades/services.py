"""Reglas de alta, baja y reactivación de membresías (BE-1.4).

El plantel sale siempre de `actor.institucion_id`, que viene del JWT. Ninguna función
recibe un `institucion_id`: así el cuerpo de una petición no puede cambiarlo.
"""
from datetime import time

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from identidades.models import MembresiaInstitucion, PerfilPersona

Rol = MembresiaInstitucion.Rol
Estado = MembresiaInstitucion.Estado


class PermisoDenegado(Exception):
    """El actor no puede administrar membresías de este plantel."""


class ReautenticacionRequerida(PermisoDenegado):
    """Falta `step_up: true` en el token."""


class MembresiaNoEncontrada(Exception):
    """No existe en el plantel del actor. No se revela si existe en otro."""


class ConflictoMembresia(Exception):
    """La operación choca con el estado actual de la membresía o del plantel."""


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

    existente = MembresiaInstitucion.objects.filter(
        usuario_id=usuario_id, institucion_id=actor.institucion_id, rol=rol
    ).first()
    if existente is not None:
        if existente.estado == Estado.INACTIVA:
            raise ConflictoMembresia("La membresía ya existe y está inactiva: hay que reactivarla.")
        raise ConflictoMembresia("La cuenta ya tiene ese rol en el plantel.")
    try:
        with transaction.atomic():
            membresia.save()
    except IntegrityError as exc:
        # Otra petición creó la misma membresía después de la consulta anterior.
        raise ConflictoMembresia("La cuenta ya tiene ese rol en el plantel.") from exc
    return membresia


@transaction.atomic
def desactivar_membresia(actor, membresia_id: int) -> MembresiaInstitucion:
    administradores = _autorizar(actor)
    membresia = _bloquear_del_plantel(actor, membresia_id)
    if membresia.estado == Estado.INACTIVA:
        raise ConflictoMembresia("La membresía ya está inactiva.")
    if membresia.rol == Rol.ADMIN_ESCOLAR and len(administradores) == 1:
        raise ConflictoMembresia("El plantel no puede quedarse sin un administrador escolar activo.")
    membresia.estado = Estado.INACTIVA
    membresia.save(update_fields=["estado"])
    return membresia


@transaction.atomic
def reactivar_membresia(actor, membresia_id: int) -> MembresiaInstitucion:
    _autorizar(actor)
    membresia = _bloquear_del_plantel(actor, membresia_id)
    if membresia.estado == Estado.ACTIVA:
        raise ConflictoMembresia("La membresía ya está activa.")
    _exigir_perfil(membresia)
    membresia.estado = Estado.ACTIVA
    membresia.save(update_fields=["estado"])
    return membresia


def _autorizar(actor) -> list[MembresiaInstitucion]:
    """Exige un administrador escolar activo con step_up. Devuelve los activos del plantel.

    Bloquea esas filas hasta el fin de la transacción: dos administradores que se
    desactivan entre sí al mismo tiempo pasan de uno en uno, y el segundo ya ve el cambio.
    También descarta a quien fue desactivado y conserva un access todavía vigente.
    """
    if actor.rol != Rol.ADMIN_ESCOLAR or not actor.institucion_id:
        raise PermisoDenegado("Solo un administrador escolar gestiona membresías.")
    if actor.step_up is not True:
        raise ReautenticacionRequerida("La operación exige reautenticación.")
    administradores = list(
        MembresiaInstitucion.objects.select_for_update()
        .filter(institucion_id=actor.institucion_id, rol=Rol.ADMIN_ESCOLAR, estado=Estado.ACTIVA)
        .order_by("pk")
    )
    # `sub` es texto en el JWT y `usuario_id` es entero en la tabla.
    if str(actor.id) not in {str(admin.usuario_id) for admin in administradores}:
        raise PermisoDenegado("El administrador escolar no está activo en el plantel.")
    return administradores


def _bloquear_del_plantel(actor, membresia_id: int) -> MembresiaInstitucion:
    try:
        return MembresiaInstitucion.objects.select_for_update().get(
            pk=membresia_id, institucion_id=actor.institucion_id
        )
    except MembresiaInstitucion.DoesNotExist as exc:
        raise MembresiaNoEncontrada("La membresía no existe en el plantel.") from exc


def _exigir_perfil(membresia: MembresiaInstitucion) -> None:
    perfil = PerfilPersona.objects.filter(usuario_id=membresia.usuario_id).first()
    if perfil is None:
        raise ValidationError({"usuario_id": "La cuenta no tiene un perfil registrado."})
    if membresia.rol == Rol.PADRE and not perfil.foto_documento_key:
        raise ValidationError({"foto_documento_key": "La foto del documento es obligatoria para PADRE."})
