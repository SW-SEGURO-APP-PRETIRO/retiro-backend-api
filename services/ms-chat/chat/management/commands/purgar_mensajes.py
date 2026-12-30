"""Borra los mensajes de más de 90 días y sus lecturas. En Compose corre como `ms-chat-retencion`."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from chat.models import MensajeChat

RETENCION = timedelta(days=90)
# Por tandas: una sola transacción grande bloquearía la tabla mientras se conversa.
TANDA = 500


class Command(BaseCommand):
    help = "Borra los mensajes de chat de más de 90 días."

    def handle(self, *args, **options):
        limite = timezone.now() - RETENCION
        borrados = 0
        while ids := list(MensajeChat.objects.filter(enviado_en__lt=limite).values_list("pk", flat=True)[:TANDA]):
            _, por_modelo = MensajeChat.objects.filter(pk__in=ids).delete()
            borrados += por_modelo.get("chat.MensajeChat", 0)
        self.stdout.write(f"Mensajes borrados: {borrados}")
