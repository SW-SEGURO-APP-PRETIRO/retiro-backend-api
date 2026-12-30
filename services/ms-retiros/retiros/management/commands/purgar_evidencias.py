"""Purga de la evidencia de entrega. Pensado para un ciclo, por ejemplo cada hora:

    python manage.py purgar_evidencias
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from retiros.almacen import almacen
from retiros.puertos import Instituciones
from retiros.purga import purgar


class Command(BaseCommand):
    help = "Borra la evidencia de entrega que ya cumplió el plazo vigente del plantel."

    def handle(self, *args, **options):
        resultado = purgar(
            almacen=almacen(),
            instituciones=Instituciones(settings.MS_INSTITUCIONES_URL, ""),
        )
        self.stdout.write(f"Evidencias borradas: {resultado.borradas}. Fallos: {resultado.fallos}.")
        if resultado.fallos:
            raise CommandError("Hubo fallos: revise el log. Lo pendiente se reintenta en la próxima ejecución.")
