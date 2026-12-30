"""`cuenta.bloqueada` con reintento: llega aunque RabbitMQ esté caído al bloquear (#21).

Se guarda como `AvisoPendiente` en la misma transacción que el bloqueo. Quien bloquea intenta
enviarlo al salir; si falla, `python manage.py enviar_avisos` lo reintenta hasta que salga.
Un aviso puede salir dos veces (por ejemplo, si el proceso cae entre publicar y borrar): las dos
copias llevan el mismo `event_id`. `ms-retiros` no anula nada nuevo la segunda vez.
"""
import json
import logging
import uuid

from django.db import DatabaseError, transaction
from django.db.models import F

from cuentas.models import AvisoPendiente
from shared import event_bus

logger = logging.getLogger(__name__)

LOTE = 100
COLA = AvisoPendiente.Cola.RETIROS


def encolar(evento: dict) -> dict:
    """Guarda el aviso. Debe llamarse dentro de la transacción del bloqueo.

    El envío queda para cuando esa transacción se confirme, y solo de esta fila. Si una
    transacción exterior la deshace, el aviso no sale.
    """
    evento = {"event_id": str(uuid.uuid4()), "version": event_bus.VERSION_EVENTO, **evento}
    aviso_id = AvisoPendiente.objects.create(cola=COLA, cuerpo=json.dumps(evento)).pk
    transaction.on_commit(lambda: _enviar_tras_el_bloqueo([aviso_id]))
    return evento


def _enviar_tras_el_bloqueo(ids: list[int]) -> None:
    """El bloqueo ya está confirmado. Un fallo de la base no lo convierte en un 500.

    `enviar` ya atrapa los fallos de RabbitMQ. Esto cubre los de la base al anotar el intento
    o borrar. El aviso queda guardado y lo reintenta `enviar_avisos`.
    """
    try:
        enviar(ids)
    except DatabaseError as exc:
        logger.warning(
            "Avisos sin enviar tras el bloqueo (causa=%s); los reintentará el worker.", type(exc).__name__
        )


def enviar(ids: list[int] | None = None, *, lote: int = LOTE) -> int:
    """Publica los avisos pendientes, del más antiguo al más nuevo, y borra los que salen.

    Con `ids`, solo esos. Un cuerpo que no es JSON se deja en la tabla y se sigue con el
    siguiente: una fila dañada no frena los bloqueos posteriores. Si RabbitMQ no responde,
    se detiene, porque el resto tampoco saldría. Nunca lanza la excepción de RabbitMQ.
    Devuelve cuántos salieron.
    """
    pendientes = AvisoPendiente.objects.order_by("pk")
    if ids is not None:
        pendientes = pendientes.filter(pk__in=ids)
    enviados = 0
    for aviso in pendientes[:lote]:
        try:
            cuerpo = json.loads(aviso.cuerpo)
        except json.JSONDecodeError:
            AvisoPendiente.objects.filter(pk=aviso.pk).update(intentos=F("intentos") + 1)
            # Sin el cuerpo: puede traer datos que no queremos en el log, y además no se lee.
            logger.warning(
                "Aviso pendiente ilegible (aviso_id=%s, cola=%s); se deja y se sigue con el siguiente.",
                aviso.pk,
                aviso.cola,
            )
            continue
        try:
            event_bus.publicar(aviso.cola, cuerpo)
        except Exception as exc:  # noqa: BLE001 - cualquier fallo deja el aviso para el reintento
            AvisoPendiente.objects.filter(pk=aviso.pk).update(intentos=F("intentos") + 1)
            logger.warning(
                "Aviso pendiente sin enviar (aviso_id=%s, cola=%s, causa=%s); se reintentará.",
                aviso.pk,
                aviso.cola,
                type(exc).__name__,
            )
            return enviados
        AvisoPendiente.objects.filter(pk=aviso.pk).delete()
        enviados += 1
    return enviados
