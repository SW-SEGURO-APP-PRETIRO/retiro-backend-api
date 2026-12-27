"""Consume la cola `notificaciones.eventos` y crea+emite notificaciones (HU-25).

Correr con: python manage.py consumir_notificaciones

Mensaje esperado (publicado por los servicios productores del evento vía shared/event_bus.py):
    {
        "destinatario_ids": [123],       # id o lista de ids de usuario
        "institucion_id": 4,             # 0 o ausente si es un evento global
        "tipo": "retiro.confirmado",
        "titulo": "Retiro confirmado",
        "mensaje": "Tu hijo fue retirado por María Pérez a las 14:05.",
        "referencia": "retiro:789",      # opcional
        "emisor_id": null                # opcional
    }
"""
import logging

from django.core.management.base import BaseCommand

from core.services import crear_y_emitir_notificacion
from shared.event_bus import consumir

logger = logging.getLogger(__name__)

COLA = "notificaciones.eventos"


def _registrar(mensaje: dict) -> None:
    crear_y_emitir_notificacion(
        destinatario_ids=mensaje["destinatario_ids"],
        institucion_id=mensaje.get("institucion_id"),
        tipo=mensaje["tipo"],
        titulo=mensaje["titulo"],
        mensaje=mensaje["mensaje"],
        referencia=mensaje.get("referencia", ""),
        emisor_id=mensaje.get("emisor_id"),
        subevento=mensaje["tipo"],
        event_id=mensaje.get("event_id"),
    )


class Command(BaseCommand):
    help = "Consume eventos de dominio de RabbitMQ y genera notificaciones (HU-25)."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Escuchando la cola '{COLA}'..."))
        consumir(COLA, _registrar)
