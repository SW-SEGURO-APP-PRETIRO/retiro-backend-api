"""Ciclo de vida de las autorizaciones, cupo de 5 y rango del temporal (BE-2.5).

Cada cambio de estado toma primero el turno del estudiante (`_tomar_turno`), comprueba la
firma guardada y vuelve a firmar.
"""
import logging
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date
from typing import Protocol

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from cuidadores.firma import firma_valida, firmar
from cuidadores.models import AutorizacionCuidador, Cuidador
from cuidadores.services import (
    Almacen,
    PermisoDenegado,
    asegurar_titular,
    exigir,
    registrar_fijo,
    registrar_temporal,
)

logger = logging.getLogger(__name__)
Estado = AutorizacionCuidador.Estado

CUPO = 5
MAX_DIAS_TEMPORAL = 7


class AutorizacionNoEncontrada(Exception):
    """No existe para el actor. No se revela si existe en otro plantel o es de otro padre."""


class ConflictoAutorizacion(Exception):
    """La operación choca con el estado actual o con el cupo."""


class FirmaInvalida(Exception):
    """La fila fue modificada fuera del servicio: se deniega la operación."""


class Vinculos(Protocol):
    """Consulta a `ms-estudiantes` si el padre representa hoy al estudiante.

    Si el servicio no responde debe lanzar una excepción, nunca devolver True.
    """

    def es_representante(self, *, institucion_id: int, perfil_id: int, estudiante_id: int) -> bool: ...


def vigentes(institucion_id: int, estudiante_id: int) -> QuerySet[AutorizacionCuidador]:
    """Aprobadas que no han vencido. Un temporal vence al terminar su último día."""
    return AutorizacionCuidador.objects.filter(
        Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=timezone.localdate()),
        institucion_id=institucion_id,
        estudiante_id=estudiante_id,
        estado=Estado.APROBADA,
    )


def esta_vigente(autorizacion: AutorizacionCuidador) -> bool:
    """Igual que `vigentes`, para una fila ya leída. Una firma alterada nunca está vigente."""
    return (
        autorizacion.estado == Estado.APROBADA
        and (autorizacion.fecha_fin is None or autorizacion.fecha_fin >= timezone.localdate())
        and firma_valida(autorizacion)
    )


def visibles(actor) -> QuerySet[AutorizacionCuidador]:
    """Las que el actor puede consultar. Leer no exige `step_up`."""
    consulta = AutorizacionCuidador.objects.filter(institucion_id=actor.institucion_id).select_related("cuidador")
    if actor.institucion_id:
        if actor.rol == "ADMIN_ESCOLAR":
            return consulta
        if actor.rol == "PADRE":
            return consulta.filter(solicitada_por_perfil_id=_perfil(actor))
        if actor.rol == "CUIDADOR_FIJO":
            # No ve solicitudes pendientes ni rechazadas: serían de estudiantes que no le confiaron.
            return consulta.filter(
                cuidador__perfil_id=_perfil(actor),
                cuidador__es_titular=False,
                estado__in=[Estado.APROBADA, Estado.REVOCADA],
            )
    raise PermisoDenegado("Su rol no permite consultar autorizaciones.")


def obtener(actor, autorizacion_id: int) -> AutorizacionCuidador:
    autorizacion = visibles(actor).filter(pk=autorizacion_id).first()
    if autorizacion is None:
        raise AutorizacionNoEncontrada("La autorización no existe.")
    return autorizacion


def solicitar_fijo(
    actor, *, estudiante_id: int, vinculos: Vinculos, almacen: Almacen, **datos
) -> AutorizacionCuidador:
    """El padre pide autorizar a un fijo. Queda pendiente y no ocupa cupo."""
    _exigir_representante(actor, estudiante_id, vinculos)
    with _fotos_reversibles(almacen) as reversible, transaction.atomic():
        _tomar_turno(actor.institucion_id, estudiante_id)
        cuidador = registrar_fijo(actor, almacen=reversible, **datos)
        if cuidador.autorizaciones.filter(
            estudiante_id=estudiante_id, estado__in=[Estado.PENDIENTE, Estado.APROBADA]
        ).exists():
            raise ConflictoAutorizacion("Ese cuidador ya tiene una solicitud o autorización para el estudiante.")
        return _crear(cuidador, estudiante_id, _perfil(actor), Estado.PENDIENTE)


def crear_temporal(
    actor,
    *,
    estudiante_id: int,
    fecha_inicio: date,
    fecha_fin: date,
    vinculos: Vinculos,
    almacen: Almacen,
    **datos,
) -> AutorizacionCuidador:
    """El padre autoriza a un temporal. Nace aprobada, sin intervención del colegio."""
    _exigir_representante(actor, estudiante_id, vinculos)
    _validar_rango(fecha_inicio, fecha_fin)
    with _fotos_reversibles(almacen) as reversible, transaction.atomic():
        _tomar_turno(actor.institucion_id, estudiante_id)
        _exigir_cupo(actor.institucion_id, estudiante_id)
        cuidador = registrar_temporal(actor, almacen=reversible, **datos)
        return _crear(
            cuidador,
            estudiante_id,
            _perfil(actor),
            Estado.APROBADA,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
        )


@transaction.atomic
def autorizar_titular(
    *, institucion_id: int, estudiante_id: int, perfil_id: int, cedula: str, nombres: str, apellidos: str
) -> AutorizacionCuidador:
    """Autoriza al propio padre cuando el colegio lo vincula. No ocupa cupo.

    Se puede repetir sin duplicar. Los datos vienen de otros servicios, nunca de una petición.
    """
    _tomar_turno(institucion_id, estudiante_id)
    titular = asegurar_titular(
        institucion_id=institucion_id, perfil_id=perfil_id, cedula=cedula, nombres=nombres, apellidos=apellidos
    )
    existente = titular.autorizaciones.filter(estudiante_id=estudiante_id, estado=Estado.APROBADA).first()
    return existente or _crear(titular, estudiante_id, perfil_id, Estado.APROBADA)


@transaction.atomic
def aprobar(actor, autorizacion_id: int, *, crear_cuenta: Callable[[Cuidador], int]) -> AutorizacionCuidador:
    """El colegio aprueba a un fijo.

    `crear_cuenta` crea su cuenta y su perfil, envía la clave temporal y devuelve el
    `perfil_id`. Solo se llama si el fijo aún no tiene perfil. Si falla, no se aprueba nada.
    """
    exigir(actor, "ADMIN_ESCOLAR")
    autorizacion = _tomar(actor, autorizacion_id)
    _exigir_pendiente(autorizacion)
    _exigir_cupo(actor.institucion_id, autorizacion.estudiante_id)
    cuidador = autorizacion.cuidador
    if cuidador.perfil_id is None:
        cuidador.perfil_id = int(crear_cuenta(cuidador))
        cuidador.save(update_fields=["perfil_id"])
    autorizacion.acceso_emitido_por_id = actor.id
    autorizacion.acceso_emitido_en = timezone.now()
    return _cambiar_estado(autorizacion, Estado.APROBADA)


@transaction.atomic
def rechazar(actor, autorizacion_id: int, *, motivo: str = "") -> AutorizacionCuidador:
    """El colegio rechaza la solicitud de un fijo."""
    exigir(actor, "ADMIN_ESCOLAR")
    motivo = motivo.strip()
    if len(motivo) > 255:
        raise ValidationError({"motivo_rechazo": "El motivo admite hasta 255 caracteres."})
    autorizacion = _tomar(actor, autorizacion_id)
    _exigir_pendiente(autorizacion)
    autorizacion.rechazada_por_id = actor.id
    autorizacion.rechazada_en = timezone.now()
    autorizacion.motivo_rechazo = motivo
    return _cambiar_estado(autorizacion, Estado.RECHAZADA)


@transaction.atomic
def revocar(actor, autorizacion_id: int, *, vinculos: Vinculos) -> AutorizacionCuidador:
    """El padre o el colegio cancelan una autorización vigente. Libera el cupo."""
    exigir(actor, "PADRE", "ADMIN_ESCOLAR")
    autorizacion = _tomar(actor, autorizacion_id)
    # Quien la solicitó puede revocarla aunque `ms-estudiantes` no responda.
    if (
        actor.rol == "PADRE"
        and autorizacion.solicitada_por_perfil_id != _perfil(actor)
        and not vinculos.es_representante(
            institucion_id=actor.institucion_id,
            perfil_id=_perfil(actor),
            estudiante_id=autorizacion.estudiante_id,
        )
    ):
        raise AutorizacionNoEncontrada("La autorización no existe.")
    if autorizacion.cuidador.es_titular:
        raise ConflictoAutorizacion("El pase del padre se retira al revocar su vínculo con el estudiante.")
    if not vigentes(autorizacion.institucion_id, autorizacion.estudiante_id).filter(pk=autorizacion.pk).exists():
        raise ConflictoAutorizacion("Solo se puede revocar una autorización vigente.")
    autorizacion.revocada_por_id = actor.id
    autorizacion.revocada_en = timezone.now()
    return _cambiar_estado(autorizacion, Estado.REVOCADA)


def _perfil(actor) -> int:
    # En el JWT es texto y en la base es un entero: la firma y las comparaciones usan el entero.
    return int(actor.perfil_id)


def _exigir_representante(actor, estudiante_id: int, vinculos: Vinculos) -> None:
    exigir(actor, "PADRE")
    if not vinculos.es_representante(
        institucion_id=actor.institucion_id, perfil_id=_perfil(actor), estudiante_id=estudiante_id
    ):
        raise PermisoDenegado("El estudiante no está vinculado a su cuenta.")


def _validar_rango(inicio: date, fin: date) -> None:
    if inicio < timezone.localdate():
        raise ValidationError({"fecha_inicio": "No puede ser una fecha pasada."})
    if not 1 <= (fin - inicio).days + 1 <= MAX_DIAS_TEMPORAL:
        raise ValidationError({"fecha_fin": f"El rango debe ser de 1 a {MAX_DIAS_TEMPORAL} días."})


def _exigir_pendiente(autorizacion: AutorizacionCuidador) -> None:
    if autorizacion.estado != Estado.PENDIENTE:
        raise ConflictoAutorizacion("La solicitud ya fue resuelta.")


def _exigir_cupo(institucion_id: int, estudiante_id: int) -> None:
    if vigentes(institucion_id, estudiante_id).filter(cuidador__es_titular=False).count() >= CUPO:
        raise ConflictoAutorizacion(f"El estudiante ya tiene {CUPO} autorizaciones vigentes.")


def _tomar_turno(institucion_id: int, estudiante_id: int) -> None:
    """Hace esperar a las demás operaciones del mismo estudiante hasta el fin de la transacción.

    Bloquear filas no basta para el cupo: si aún no hay ninguna, seis altas simultáneas
    contarían cero. SQLite, que solo se usa en pruebas, ya admite un único escritor.
    """
    if connection.vendor != "microsoft":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SET NOCOUNT ON; DECLARE @r int; "
            "EXEC @r = sp_getapplock @Resource = %s, @LockMode = 'Exclusive', "
            "@LockOwner = 'Transaction', @LockTimeout = 10000; SELECT @r;",
            [f"autorizaciones:{institucion_id}:{estudiante_id}"],
        )
        if cursor.fetchone()[0] < 0:
            raise ConflictoAutorizacion("Hay otra operación en curso para el estudiante. Intente de nuevo.")


def _tomar(actor, autorizacion_id: int) -> AutorizacionCuidador:
    """Bloquea la autorización dentro del plantel del actor y comprueba su firma."""
    consulta = AutorizacionCuidador.objects.filter(pk=autorizacion_id, institucion_id=actor.institucion_id)
    estudiante_id = consulta.values_list("estudiante_id", flat=True).first()
    if estudiante_id is None:
        raise AutorizacionNoEncontrada("La autorización no existe.")
    _tomar_turno(actor.institucion_id, estudiante_id)
    autorizacion = consulta.select_for_update().select_related("cuidador").get()
    if not firma_valida(autorizacion):
        logger.error("Firma inválida en la autorización %s", autorizacion.pk)
        raise FirmaInvalida("La autorización no supera la comprobación de integridad.")
    return autorizacion


def _crear(
    cuidador: Cuidador, estudiante_id: int, perfil_id: int, estado: str, **rango
) -> AutorizacionCuidador:
    autorizacion = AutorizacionCuidador.objects.create(
        institucion_id=cuidador.institucion_id,
        cuidador=cuidador,
        estudiante_id=estudiante_id,
        solicitada_por_perfil_id=perfil_id,
        estado=estado,
        **rango,
    )
    # La firma incluye el id, que solo existe después de insertar.
    autorizacion.firma_hmac = firmar(autorizacion)
    autorizacion.save(update_fields=["firma_hmac"])
    return autorizacion


def _cambiar_estado(autorizacion: AutorizacionCuidador, estado: str) -> AutorizacionCuidador:
    autorizacion.estado = estado
    autorizacion.firma_hmac = firmar(autorizacion)
    autorizacion.save()
    return autorizacion


@contextmanager
def _fotos_reversibles(almacen: Almacen):
    """Borra las fotos guardadas en el bloque si la transacción no se confirma."""
    nuevas = []

    class Registro:
        def guardar(self, key: str, data: bytes) -> None:
            almacen.guardar(key, data)
            nuevas.append(key)

        def eliminar(self, key: str) -> None:
            almacen.eliminar(key)
            nuevas.remove(key)

    try:
        yield Registro()
    except Exception:
        for key in nuevas:
            try:
                almacen.eliminar(key)
            except Exception:
                logger.exception("Quedó una foto sin registro: %s", key)
        raise
