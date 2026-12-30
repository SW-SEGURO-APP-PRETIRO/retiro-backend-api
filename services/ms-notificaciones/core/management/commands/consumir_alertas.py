"""Consume la cola `alertas.actividad_sospechosa` (publicada por ms-auditoria y por
ms-retiros, HU-36) y la reenvía en vivo a los administradores conectados (HU-27).

Correr con: python manage.py consumir_alertas

Mensaje esperado (ver services/ms-auditoria/core/management/commands/consumir_auditoria.py):
    {
        "institucion_id": 4,
        "actor_id": 123,
        "motivo": "3 eventos fallidos del mismo usuario en los últimos 5 minutos",
        "fecha": "2026-12-08T10:00:00+00:00",
        "puerta_id": 7,
        "destinos": ["ADMIN_ESCOLAR"],
    }

`destinos` (#110) es opcional: distingue a quién avisar cuando el mismo tipo de
evento debe notificar a roles distintos según su severidad (p. ej. ms-retiros avisa
solo al colegio con 3 QR inválidos seguidos, y también al administrador del sistema
con 5). Si el mensaje no trae `destinos`, se mantiene el comportamiento anterior:
avisar a ambos roles.
"""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.management.base import BaseCommand

from core.services import ADMIN_SISTEMA, GRUPO_ADMIN_SISTEMA, grupo_admin_escolar
from shared.event_bus import consumir

logger = logging.getLogger(__name__)

COLA = "alertas.actividad_sospechosa"
ADMIN_ESCOLAR = "ADMIN_ESCOLAR"


def _registrar(mensaje: dict) -> None:
    capa = get_channel_layer()
    if capa is None:
        return

    payload = {
        "evento": "alerta.actividad_sospechosa",
        "institucion_id": mensaje.get("institucion_id"),
        "actor_id": mensaje.get("actor_id"),
        "motivo": mensaje.get("motivo"),
        "fecha": mensaje.get("fecha"),
        "puerta_id": mensaje.get("puerta_id"),
    }
    institucion_id = mensaje.get("institucion_id")
    # #110: si no trae `destinos`, se avisa a ambos roles, como antes.
    destinos = mensaje.get("destinos") or [ADMIN_SISTEMA, ADMIN_ESCOLAR]

    grupos = []
    if ADMIN_SISTEMA in destinos:
        grupos.append(GRUPO_ADMIN_SISTEMA)
    if ADMIN_ESCOLAR in destinos and institucion_id:
        grupos.append(grupo_admin_escolar(institucion_id))

    for grupo in grupos:
        async_to_sync(capa.group_send)(
            grupo,
            {"type": "notificacion.mensaje", "evento": payload["evento"], "subevento": "", "por_usuario": {"*": payload}},
        )


class Command(BaseCommand):
    help = "Reenvía en vivo a los admins las alertas de actividad sospechosa de ms-auditoria."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Escuchando la cola '{COLA}'..."))
        consumir(COLA, _registrar)
