"""Retención controlada del chat (documento de arquitectura, sección 3.4):
python manage.py purgar_mensajes_chat borra lo viejo para no desbordar la base."""
import pytest
from django.core.management import call_command
from django.utils import timezone

from core.models import MensajeChat
from core.services import _asegurar_sala_general

pytestmark = pytest.mark.django_db


def _crear_mensaje(dias_de_antiguedad):
    # enviado_en es auto_now_add: hay que retrasarlo con un update() aparte.
    sala = _asegurar_sala_general(4)
    mensaje = MensajeChat.objects.create(institucion_id=4, sala=sala, autor_id=1, contenido="hola")
    MensajeChat.objects.filter(pk=mensaje.pk).update(
        enviado_en=timezone.now() - timezone.timedelta(days=dias_de_antiguedad)
    )
    mensaje.refresh_from_db()
    return mensaje


def test_purga_borra_solo_lo_mas_viejo_que_el_umbral():
    viejo = _crear_mensaje(dias_de_antiguedad=100)
    reciente = _crear_mensaje(dias_de_antiguedad=5)

    call_command("purgar_mensajes_chat", "--dias", "90")

    assert not MensajeChat.objects.filter(pk=viejo.pk).exists()
    assert MensajeChat.objects.filter(pk=reciente.pk).exists()


def test_purga_respeta_el_umbral_personalizado():
    mensaje = _crear_mensaje(dias_de_antiguedad=40)

    call_command("purgar_mensajes_chat", "--dias", "90")
    assert MensajeChat.objects.filter(pk=mensaje.pk).exists()

    call_command("purgar_mensajes_chat", "--dias", "30")
    assert not MensajeChat.objects.filter(pk=mensaje.pk).exists()
