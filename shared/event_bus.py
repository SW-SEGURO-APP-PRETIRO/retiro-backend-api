"""Helpers mínimos para publicar y consumir eventos de dominio en RabbitMQ.

Uso típico (ms-retiros publica, ms-auditoria y ms-notificaciones consumen):

    from shared.event_bus import publicar
    publicar("retiro.confirmado", {"retiro_id": 123, "institucion_id": 4})

    from shared.event_bus import consumir
    def manejar(evento):
        ...
    consumir("audit.events", manejar)  # bloquea el proceso; úsalo en un management command aparte
"""
import json
import logging
import uuid

import pika
from django.conf import settings

logger = logging.getLogger(__name__)

COLA_AUDITORIA = "audit.events"
VERSION_EVENTO = "1.0"
_CLAVES_SENSIBLES = frozenset(
    {"contrasena", "password", "token", "secret", "totp_secret", "fernet_key"}
)


class ErrorPublicacionEvento(RuntimeError):
    """Error al publicar un evento obligatorio en el bus de mensajería o sincronizar estado."""


def ip_cliente(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    remote = request.META.get("REMOTE_ADDR")
    return str(remote).strip()[:45] if remote else None


def _sanitizar_detalle(detalle: dict | None) -> dict:
    if not detalle:
        return {}
    return {
        clave: valor
        for clave, valor in detalle.items()
        if str(clave).lower() not in _CLAVES_SENSIBLES
    }


def _conexion() -> pika.BlockingConnection:
    return pika.BlockingConnection(pika.URLParameters(settings.RABBITMQ_URL))


def publicar(cola: str, evento: dict) -> None:
    conexion = _conexion()
    try:
        canal = conexion.channel()
        canal.queue_declare(queue=cola, durable=True)
        canal.basic_publish(
            exchange="",
            routing_key=cola,
            body=json.dumps(evento),
            properties=pika.BasicProperties(delivery_mode=2),
        )
    finally:
        conexion.close()


def publicar_evento_auditoria(
    *,
    institucion_id: int,
    categoria: str,
    tipo: str,
    actor_id: int | None,
    ip_origen: str | None = None,
    resultado: str = "EXITO",
    detalle: dict | None = None,
    obligatorio: bool = False,
) -> str:
    """Publica un evento versionado e idempotente en `audit.events`."""
    event_id = str(uuid.uuid4())
    detalle_limpio = _sanitizar_detalle(detalle)
    evento = {
        "version": VERSION_EVENTO,
        "event_id": event_id,
        "institucion_id": institucion_id,
        "categoria": categoria,
        "tipo": tipo,
        "actor_id": actor_id,
        "ip_origen": ip_origen,
        "resultado": resultado,
        "detalle": {
            "version": VERSION_EVENTO,
            "event_id": event_id,
            **detalle_limpio,
        },
    }
    try:
        publicar(COLA_AUDITORIA, evento)
    except Exception as exc:  # noqa: BLE001
        if obligatorio:
            logger.error(
                "No se pudo publicar evento obligatorio %s (event_id=%s) en %s.",
                tipo,
                event_id,
                COLA_AUDITORIA,
                exc_info=True,
            )
            raise ErrorPublicacionEvento(
                "No se pudo publicar el evento obligatorio de auditoría."
            ) from exc
        logger.warning(
            "No se pudo publicar evento %s (event_id=%s) en %s; la operación local continuó.",
            tipo,
            event_id,
            COLA_AUDITORIA,
            exc_info=True,
        )
    return event_id


def consumir(cola: str, callback) -> None:
    conexion = _conexion()
    canal = conexion.channel()
    canal.queue_declare(queue=cola, durable=True)

    def _envoltorio(ch, method, properties, body):
        callback(json.loads(body))
        ch.basic_ack(delivery_tag=method.delivery_tag)

    canal.basic_qos(prefetch_count=1)
    canal.basic_consume(queue=cola, on_message_callback=_envoltorio)
    canal.start_consuming()
