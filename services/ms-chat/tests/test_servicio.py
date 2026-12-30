"""Purga, consulta a ms-identidades, tablas y configuración."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
import urllib3
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone

from chat import identidades
from chat.management.commands import purgar_mensajes
from chat.models import LecturaMensajeChat, MensajeChat, SalaChat


def test_db_chat_tiene_solo_las_cuatro_tablas_oficiales():
    assert {modelo.__name__ for modelo in apps.get_app_config("chat").get_models()} == {
        "SalaChat", "SalaParticipante", "MensajeChat", "LecturaMensajeChat",
    }


def test_los_grupos_no_se_mezclan_con_los_de_ms_notificaciones():
    from config import settings as reales

    assert reales.CHANNEL_LAYERS["default"]["CONFIG"]["prefix"] == "chat"
    assert settings.ASGI_APPLICATION == "config.asgi.application"


@pytest.mark.django_db
def test_la_purga_borra_a_los_90_dias_con_sus_lecturas(monkeypatch):
    monkeypatch.setattr(purgar_mensajes, "TANDA", 2)
    sala = SalaChat.objects.create(institucion_id=4, tipo="GENERAL")

    def crear(antiguedad):
        mensaje = MensajeChat.objects.create(institucion_id=4, sala=sala, autor_id=1, contenido="x")
        LecturaMensajeChat.objects.create(mensaje=mensaje, usuario_id=2)
        MensajeChat.objects.filter(pk=mensaje.pk).update(enviado_en=timezone.now() - antiguedad)
        return mensaje.pk

    for _ in range(5):
        crear(timedelta(days=90, minutes=1))
    vigente = crear(timedelta(days=89, hours=23))
    call_command("purgar_mensajes")
    assert list(MensajeChat.objects.values_list("pk", flat=True)) == [vigente]
    assert list(LecturaMensajeChat.objects.values_list("mensaje_id", flat=True)) == [vigente]
    assert SalaChat.objects.count() == 1


@pytest.fixture
def respuestas(monkeypatch):
    pedidas = []

    def preparar(estado, cuerpo=None):
        def pedir(metodo, url, **opciones):
            pedidas.append((metodo, url, opciones["headers"]))
            if isinstance(estado, Exception):
                raise estado
            return SimpleNamespace(status=estado, data=json.dumps(cuerpo).encode())

        monkeypatch.setattr(identidades._pool, "request", pedir)
        return pedidas

    return preparar


def test_pertenece_si_hay_una_membresia_activa_en_el_plantel(respuestas):
    pedidas = respuestas(200, {"perfil_id": 8, "membresias": [{"rol": "PADRE", "institucion_id": 4}]})
    assert identidades.usa_el_chat_en(2, 4) is True
    assert identidades.usa_el_chat_en(2, 7) is False
    metodo, url, cabeceras = pedidas[0]
    assert (metodo, url) == ("GET", "http://ms-identidades:8000/api/v1/identidades/internos/usuarios/2/contexto/")
    assert cabeceras["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
    respuestas(404, {"detalle": "x"})
    assert identidades.usa_el_chat_en(2, 4) is False


@pytest.mark.parametrize("rol, usa", [("ADMIN_ESCOLAR", True), ("GUARDIA", False), ("CUIDADOR_FIJO", False)])
def test_no_se_abre_una_privada_con_quien_no_usa_el_chat(respuestas, rol, usa):
    respuestas(200, {"perfil_id": 8, "membresias": [{"rol": rol, "institucion_id": 4}]})
    assert identidades.usa_el_chat_en(2, 4) is usa


@pytest.mark.parametrize(
    "estado, cuerpo",
    [(401, {}), (500, {}), (200, []), (200, {"membresias": None}), (urllib3.exceptions.HTTPError("x"), None)],
)
def test_sin_respuesta_clara_falla_cerrado(respuestas, estado, cuerpo):
    respuestas(estado, cuerpo)
    with pytest.raises(identidades.ServicioNoDisponible):
        identidades.usa_el_chat_en(2, 4)


def test_el_cortacircuito_deja_de_llamar_tras_cinco_caidas(respuestas):
    pedidas = respuestas(503, {})
    for _ in range(8):
        with pytest.raises(identidades.ServicioNoDisponible):
            identidades.usa_el_chat_en(2, 4)
    assert len(pedidas) == 5


def test_sin_token_interno_no_llama(respuestas, settings):
    pedidas = respuestas(200, {"membresias": []})
    settings.INTERNAL_SERVICE_TOKEN = ""
    with pytest.raises(identidades.ServicioNoDisponible):
        identidades.usa_el_chat_en(2, 4)
    assert pedidas == []
