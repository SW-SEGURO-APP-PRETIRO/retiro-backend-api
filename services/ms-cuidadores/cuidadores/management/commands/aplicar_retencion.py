"""Retención de fotos de documento. Pensado para un cron, por ejemplo cada hora:

    python manage.py aplicar_retencion
"""
from django.core.management.base import BaseCommand, CommandError

from cuidadores import puertos, retencion


class Command(BaseCommand):
    help = "Completa los temporales vencidos y borra las fotos que ya no deben conservarse."

    def handle(self, *args, **options):
        resultado = retencion.aplicar(almacen=puertos.almacen())
        self.stdout.write(
            f"Completadas: {resultado.completadas}. Fotos borradas: {resultado.fotos_borradas}. "
            f"Fallos: {resultado.fallos}."
        )
        if resultado.fallos:
            raise CommandError("Hubo fallos: revise el log. Lo pendiente se reintenta en la próxima ejecución.")
