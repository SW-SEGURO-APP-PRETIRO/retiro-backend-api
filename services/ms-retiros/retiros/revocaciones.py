"""Anula pases con los avisos de la cola `retiros.revocaciones` (BE-3.3).

- `cuenta.bloqueada`, de `ms-auth`: los que emitió esa cuenta, en cualquier plantel.
- `membresia.desactivada`, de `ms-identidades`: los que emitió esa cuenta en ese plantel.
- `autorizacion.revocada`, de `ms-cuidadores`: los que incluyen esa autorización. Un QR grupal muere entero.

No hace falta recordar qué avisos ya se atendieron: repetir uno no encuentra nada nuevo que anular.
"""
import logging
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from retiros import vigencia
from retiros.emision import cambiar_estado, tomar_turno, turno_autorizacion, turno_cuenta
from retiros.firma import firma_valida
from retiros.models import PaseQR, SesionSalida

logger = logging.getLogger(__name__)
MAX_ID = 2**63 - 1


class EventoInvalido(ValueError):
    """Le falta un dato o no tiene el formato acordado. Termina en `retiros.revocaciones.dlq`."""


def atender(evento: dict) -> None:
    tipo = evento.get("tipo")
    if tipo == "autorizacion.revocada":
        anulados = _revocar_autorizacion(_id(evento, "institucion_id"), _id(evento, "autorizacion_id"))
    elif tipo == "membresia.desactivada":
        anulados = _revocar_cuenta(_id(evento, "usuario_id"), _id(evento, "institucion_id"), _fecha(evento))
    elif tipo == "cuenta.bloqueada":
        # La cuenta es global: no se mira `institucion_id`, que llega en null.
        anulados = _revocar_cuenta(_id(evento, "usuario_id"), None, _fecha(evento))
    else:
        raise EventoInvalido("tipo")
    logger.info("%s atendido: event_id=%s pases_anulados=%s", tipo, evento.get("event_id"), anulados)


@transaction.atomic
def _revocar_autorizacion(institucion_id: int, autorizacion_id: int) -> int:
    tomar_turno(turno_autorizacion(institucion_id, autorizacion_id))
    vigencia.anotar_autorizacion(institucion_id, autorizacion_id)
    return _anular({"institucion_id": institucion_id, "estudiantes__autorizacion_id": autorizacion_id})


@transaction.atomic
def _revocar_cuenta(usuario_id: int, institucion_id: int | None, hasta: datetime) -> int:
    tomar_turno(turno_cuenta(usuario_id))
    vigencia.anotar_cuenta(usuario_id, institucion_id, hasta)
    plantel = {} if institucion_id is None else {"institucion_id": institucion_id}
    return _anular({"emisor_id": usuario_id, **plantel}, hasta)


def _anular(filtro: dict, hasta: datetime | None = None) -> int:
    """Anula los pases vivos de ese filtro y cierra sus sesiones. Devuelve cuántos pases anuló."""
    afectados = PaseQR.objects.filter(**filtro)
    sesiones = set(afectados.filter(sesion__estado=SesionSalida.Estado.VIGENTE).values_list("sesion_id", flat=True))
    estaticos = set(
        afectados.filter(tipo=PaseQR.Tipo.ESTATICO, estado=PaseQR.Estado.VIGENTE).values_list("pk", flat=True)
    )
    vivos = PaseQR.objects.select_for_update().filter(estado=PaseQR.Estado.VIGENTE)
    anulados = 0
    # Primero la sesión y después el pase, como al rotar y al consumir. Lo que se decide se lee ya bloqueado.
    for sesion in SesionSalida.objects.select_for_update().filter(pk__in=sesiones).order_by("pk"):
        pases = list(vivos.filter(sesion_id=sesion.pk))
        if sesion.estado != SesionSalida.Estado.VIGENTE or any(_es_posterior(pase, hasta) for pase in pases):
            continue
        anulados += sum(_anular_pase(pase) for pase in pases)
        sesion.estado = SesionSalida.Estado.ANULADA
        sesion.save(update_fields=["estado"])
    for pase in vivos.filter(pk__in=estaticos).order_by("pk"):
        if not _es_posterior(pase, hasta):
            anulados += _anular_pase(pase)
    return anulados


def _es_posterior(pase: PaseQR, hasta: datetime | None) -> bool:
    """Se emitió con un ingreso posterior a la revocación: un aviso atrasado no lo toca.

    Se mira la hora del access y no la del pase. Con un access viejo se puede emitir justo después del
    bloqueo, mientras el aviso viaja, y ese pase sí debe morir.
    """
    return hasta is not None and firma_valida(pase) and pase.acceso_emitido_en > hasta


def _anular_pase(pase: PaseQR) -> bool:
    if not firma_valida(pase):
        # No se vuelve a firmar: eso daría por buena una fila alterada. Con la firma mala ya no sirve.
        logger.error("Firma inválida en el pase %s al revocarlo", pase.pk)
        return False
    cambiar_estado(pase, PaseQR.Estado.ANULADO)
    return True


def _id(evento: dict, campo: str) -> int:
    valor = evento.get(campo)
    # bool es subclase de int: True no es un id.
    if type(valor) is not int or not 0 < valor <= MAX_ID:
        raise EventoInvalido(campo)
    return valor


def _fecha(evento: dict) -> datetime:
    try:
        fecha = datetime.fromisoformat(evento.get("ocurrido_en"))
    except (TypeError, ValueError) as exc:
        raise EventoInvalido("ocurrido_en") from exc
    if fecha.tzinfo is None:
        raise EventoInvalido("ocurrido_en")
    # Una fecha futura dejaría sin emitir también a quien ingrese después.
    return min(fecha, timezone.now())
