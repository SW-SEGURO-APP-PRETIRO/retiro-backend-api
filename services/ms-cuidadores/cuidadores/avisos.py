"""Avisos de revocación con reintento: llegan aunque RabbitMQ esté caído al revocar (#116).

`autorizacion.revocada` va a `retiros.revocaciones`: `ms-retiros` anula los pases que incluyen esa
autorización. El aviso se guarda como `AvisoPendiente` en la misma transacción que la revocación. Al
confirmarse, se intenta enviar enseguida; si falla, `python manage.py enviar_avisos` lo reintenta hasta
que salga. Es el mismo patrón que `ms-identidades` usa para `membresia.desactivada`.

Un aviso puede salir dos veces (por ejemplo, si el proceso cae entre publicar y borrar): las dos copias
llevan el mismo `event_id`, y anular dos veces los mismos pases no cambia nada en `ms-retiros`.
"""
import json
import logging

from django.db import DatabaseError, transaction
from django.db.models import F

from cuidadores.models import AvisoPendiente
from shared import event_bus

logger = logging.getLogger(__name__)

LOTE = 100


def encolar(evento: dict) -> None:
    """Guarda el aviso. Debe llamarse dentro de la transacción de la revocación."""
    aviso = AvisoPendiente.objects.create(cola=AvisoPendiente.Cola.RETIROS, cuerpo=json.dumps(evento))
    transaction.on_commit(lambda: _enviar_tras_revocar([aviso.pk]))


def _enviar_tras_revocar(ids: list[int]) -> None:
    """La revocación ya está confirmada: un fallo de la base aquí no debe convertirla en un 500.

    `enviar` ya atrapa los fallos de RabbitMQ; esto cubre los de la base al anotar el intento o borrar
    el aviso. El aviso queda guardado y lo reintenta `enviar_avisos`.
    """
    try:
        enviar(ids)
    except DatabaseError as exc:
        logger.warning("Aviso sin enviar tras revocar (causa=%s); lo reintentará el worker.", type(exc).__name__)


def enviar(ids: list[int] | None = None, *, lote: int = LOTE) -> int:
    """Publica los avisos pendientes, del más antiguo al más nuevo, y borra los que salen.

    Con `ids`, solo esos. Se detiene en el primer fallo: si RabbitMQ no responde, el resto tampoco
    saldría. Nunca lanza la excepción: la revocación ya quedó guardada. Devuelve cuántos salieron.
    """
    pendientes = AvisoPendiente.objects.order_by("pk")
    if ids is not None:
        pendientes = pendientes.filter(pk__in=ids)
    enviados = 0
    for aviso in pendientes[:lote]:
        try:
            event_bus.publicar(aviso.cola, json.loads(aviso.cuerpo))
        except Exception as exc:  # noqa: BLE001 - cualquier fallo deja el aviso para el reintento
            AvisoPendiente.objects.filter(pk=aviso.pk).update(intentos=F("intentos") + 1)
            # Sin el cuerpo: solo ids de la fila y la causa.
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
