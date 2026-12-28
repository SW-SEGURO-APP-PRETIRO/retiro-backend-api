"""Lee `retiros.revocaciones` y anula pases. Correr con: python manage.py consumir_revocaciones"""
import logging
import time

from django.core.management.base import BaseCommand
from django.db import InterfaceError, OperationalError, close_old_connections

from retiros.emision import ConflictoPase
from retiros.puertos import ServicioNoDisponible
from retiros.revocaciones import atender
from shared.event_bus import COLA_REVOCACIONES_RETIROS, consumir

logger = logging.getLogger(__name__)
ESPERA_SEGUNDOS = 5


def procesar(evento: dict) -> None:
    """Si Redis o la base no responden, o el turno está ocupado, espera y repite.

    `consumir` reintenta tres veces seguidas y aparta el mensaje: en una caída de segundos, los
    pases quedarían vivos.
    """
    while True:
        close_old_connections()
        try:
            return atender(evento)
        except (ServicioNoDisponible, ConflictoPase, OperationalError, InterfaceError) as exc:
            causa = type(exc.__cause__ or exc).__name__
            logger.error("Revocación en espera: causa=%s; se repite en %s s", causa, ESPERA_SEGUNDOS)
            time.sleep(ESPERA_SEGUNDOS)


class Command(BaseCommand):
    help = "Anula los pases de una cuenta bloqueada, una membresía dada de baja o una autorización revocada."

    def handle(self, *args, **opciones):
        self.stdout.write(f"Escuchando la cola '{COLA_REVOCACIONES_RETIROS}'...")
        consumir(COLA_REVOCACIONES_RETIROS, procesar)
