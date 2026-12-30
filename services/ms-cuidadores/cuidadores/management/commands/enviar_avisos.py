"""Reintenta los avisos de revocación pendientes. Correr con: python manage.py enviar_avisos"""
import logging
import time

from django.core.management.base import BaseCommand
from django.db import InterfaceError, OperationalError, close_old_connections

from cuidadores import avisos

logger = logging.getLogger(__name__)
ESPERA_SEGUNDOS = 5


class Command(BaseCommand):
    help = "Publica en RabbitMQ los avisos de autorizacion.revocada que no salieron al revocar."

    def add_arguments(self, parser):
        parser.add_argument("--una-vez", action="store_true", help="Envía lo pendiente y termina.")
        parser.add_argument("--espera", type=float, default=ESPERA_SEGUNDOS, help="Segundos entre rondas.")

    def handle(self, *args, una_vez=False, espera=ESPERA_SEGUNDOS, **opciones):
        self.stdout.write("Enviando avisos de revocación pendientes...")
        while True:
            close_old_connections()
            try:
                enviados = avisos.enviar()
            except (OperationalError, InterfaceError) as exc:
                # La base no responde: los avisos siguen guardados; se repite en la siguiente ronda.
                logger.error("Avisos en espera: causa=%s", type(exc.__cause__ or exc).__name__)
                enviados = 0
            if enviados:
                logger.info("Avisos de revocación enviados: %s", enviados)
            # Si salió un lote completo, puede haber más: se sigue sin esperar.
            if enviados < avisos.LOTE:
                if una_vez:
                    return
                time.sleep(espera)
