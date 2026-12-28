"""Avisos de revocación con reintento: llegan aunque RabbitMQ esté caído al dar la baja (#41, #84).

`membresia.desactivada` va a dos colas, una copia por servicio receptor:

- `auth.revocaciones`: `ms-auth` cierra las sesiones de esa cuenta en ese plantel.
- `retiros.revocaciones`: `ms-retiros` invalida sus pases.

Cada copia se guarda como `AvisoPendiente` en la misma transacción que la baja. Al confirmarse, se
intenta enviar enseguida; si falla, `python manage.py enviar_avisos` la reintenta hasta que salga.
Un aviso puede salir dos veces (por ejemplo, si el proceso cae entre publicar y borrar): las dos
copias llevan el mismo `event_id` y el receptor descarta la repetida.
"""
import json
import logging
import uuid

from django.db import DatabaseError, transaction
from django.db.models import F

from identidades.models import AvisoPendiente
from shared import event_bus

logger = logging.getLogger(__name__)

LOTE = 100


def encolar(evento: dict) -> dict:
    """Guarda una copia para cada cola. Debe llamarse dentro de la transacción de la baja."""
    evento = {"event_id": str(uuid.uuid4()), "version": event_bus.VERSION_EVENTO, **evento}
    cuerpo = json.dumps(evento)
    ids = [AvisoPendiente.objects.create(cola=cola, cuerpo=cuerpo).pk for cola in AvisoPendiente.Cola.values]
    transaction.on_commit(lambda: _enviar_tras_la_baja(ids))
    return evento


def _enviar_tras_la_baja(ids: list[int]) -> None:
    """La baja ya está confirmada: un fallo de la base aquí no debe convertirla en un 500.

    `enviar` ya atrapa los fallos de RabbitMQ; esto cubre los de la base al anotar el intento o
    borrar el aviso. Los avisos quedan guardados y los reintenta `enviar_avisos`.
    """
    try:
        enviar(ids)
    except DatabaseError as exc:
        logger.warning("Avisos sin enviar tras la baja (causa=%s); los reintentará el worker.", type(exc).__name__)


def enviar(ids: list[int] | None = None, *, lote: int = LOTE) -> int:
    """Publica los avisos pendientes, del más antiguo al más nuevo, y borra los que salen.

    Con `ids`, solo esos. Se detiene en el primer fallo: si RabbitMQ no responde, el resto
    tampoco saldría. Nunca lanza la excepción: la baja ya quedó guardada. Devuelve cuántos salieron.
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
