"""Reintenta `pase.emitido` y `retiro.confirmado`. Correr con: python manage.py enviar_avisos"""
import logging
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import InterfaceError, OperationalError, close_old_connections

from retiros import publicacion

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Publica en RabbitMQ los avisos de pase y de retiro que no salieron al guardarlos."

    def add_arguments(self, parser):
        parser.add_argument("--una-vez", action="store_true", help="Envía lo pendiente y termina.")
        parser.add_argument(
            "--espera", type=float, default=settings.AVISOS_ESPERA_SEGUNDOS, help="Segundos entre rondas."
        )

    def handle(self, *args, una_vez=False, espera=None, **opciones):
        if espera is None:
            espera = settings.AVISOS_ESPERA_SEGUNDOS
        self.stdout.write("Enviando avisos de pase y de retiro pendientes...")
        while True:
            close_old_connections()
            try:
                enviados = publicacion.enviar()
            except (OperationalError, InterfaceError) as exc:
                # La base no responde: los avisos siguen guardados; se repite en la siguiente ronda.
                logger.error("Avisos en espera: causa=%s", type(exc.__cause__ or exc).__name__)
                enviados = 0
            if enviados:
                logger.info("Avisos de pase y de retiro enviados: %s", enviados)
            # Si salió un lote completo, puede haber más: se sigue sin esperar.
            if enviados < settings.AVISOS_LOTE:
                if una_vez:
                    return
                time.sleep(espera)
