"""Retención controlada del chat (documento de arquitectura, sección 3.4): borra los
mensajes con más de N días para evitar que `MensajeChat` crezca sin límite.

Pensado para un cron del equipo (p. ej. una vez al día), no para correr a mano:
    python manage.py purgar_mensajes_chat            # 90 días (default)
    python manage.py purgar_mensajes_chat --dias 30  # otro umbral
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import MensajeChat

RETENCION_DIAS_DEFAULT = 90


class Command(BaseCommand):
    help = "Borra los mensajes de chat con más de N días (retención controlada)."

    def add_arguments(self, parser):
        parser.add_argument("--dias", type=int, default=RETENCION_DIAS_DEFAULT)

    def handle(self, *args, **options):
        limite = timezone.now() - timezone.timedelta(days=options["dias"])
        borrados, _ = MensajeChat.objects.filter(enviado_en__lt=limite).delete()
        self.stdout.write(self.style.SUCCESS(f"Borrados {borrados} mensajes de más de {options['dias']} días."))
