"""Ficha interna del estudiante para la puerta (BE-3.4)."""
import base64
from datetime import date

import pytest
from rest_framework.test import APIClient

from estudiantes.models import Estudiante
from shared.fotos_documento import cifrar_foto_documento, descifrar_foto_documento
from tests.conftest import generar_png_bytes

pytestmark = pytest.mark.django_db

TOKEN = "token-interno-solo-para-pruebas-0123456789"


@pytest.fixture
def token_interno(settings):
    settings.INTERNAL_SERVICE_TOKEN = TOKEN


def url(pk):
    return f"/api/v1/estudiantes/internos/{pk}/ficha/"


def cliente(token=TOKEN):
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token)
    return api


def estudiante(**extra):
    return Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Luis",
        apellidos="Paz",
        fecha_nacimiento=date(2016, 8, 20),
        curso_id=1,
        **extra,
    )


def test_la_ficha_trae_la_foto_y_no_la_fecha_de_nacimiento(token_interno, fake_storage):
    png = generar_png_bytes()
    cifrado, _ = cifrar_foto_documento(png)
    fake_storage.guardar("clave-estudiante", cifrado)
    pk = estudiante(foto_key="clave-estudiante").pk
    respuesta = cliente().get(url(pk), {"institucion_id": 1})
    assert respuesta.status_code == 200, respuesta.json()
    cuerpo = respuesta.json()
    esperado, mime = descifrar_foto_documento(cifrado)
    assert cuerpo["numero_documento"] == "1710034065"
    assert cuerpo["estado"] == "ACTIVO" and cuerpo["hora_salida_especial"] is None
    assert cuerpo["foto_documento"]["tipo"] == mime
    assert base64.b64decode(cuerpo["foto_documento"]["contenido"]) == esperado
    assert "fecha_nacimiento" not in cuerpo and "foto_key" not in cuerpo
    assert "clave-estudiante" not in respuesta.content.decode()


def test_sin_foto_la_ficha_sigue_y_la_deja_en_null(token_interno):
    pk = estudiante().pk
    cuerpo = cliente().get(url(pk), {"institucion_id": 1}).json()
    assert cuerpo["foto_documento"] is None and cuerpo["estado"] == "ACTIVO"


def test_otro_plantel_o_sin_token_no_entrega_la_ficha(token_interno):
    pk = estudiante().pk
    assert cliente().get(url(pk), {"institucion_id": 2}).status_code == 404
    assert APIClient().get(url(pk), {"institucion_id": 1}).status_code == 401
    assert cliente("otro").get(url(pk), {"institucion_id": 1}).status_code == 401


def test_token_vacio_rechaza_a_todos(settings):
    settings.INTERNAL_SERVICE_TOKEN = ""
    pk = estudiante().pk
    assert cliente(TOKEN).get(url(pk), {"institucion_id": 1}).status_code == 401


def test_si_la_foto_no_esta_en_el_almacen_responde_503_sin_la_clave(token_interno, fake_storage):
    pk = estudiante(foto_key="clave-que-no-esta").pk
    respuesta = cliente().get(url(pk), {"institucion_id": 1})
    assert respuesta.status_code == 503
    assert "clave-que-no-esta" not in respuesta.content.decode()
