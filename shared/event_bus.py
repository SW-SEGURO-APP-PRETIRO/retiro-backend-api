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

import pika
from django.conf import settings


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
