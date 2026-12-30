"""Ficha interna de quien retira, para la puerta (BE-3.4)."""
import base64

import pytest
from rest_framework.test import APIClient

from cuidadores import puertos
from cuidadores.models import AutorizacionCuidador, Cuidador
from cuidadores.autorizaciones import _crear
from shared.fotos_documento import cifrar_foto_documento, descifrar_foto_documento
from tests.conftest import PLANTEL, AlmacenEnMemoria, cedula, imagen
from tests.test_api import fila, interno

pytestmark = pytest.mark.django_db


@pytest.fixture
def almacen(monkeypatch):
    falso = AlmacenEnMemoria()
    monkeypatch.setattr(puertos, "almacen", lambda: falso)
    return falso


def url(pk):
    return f"/api/v1/cuidadores/internos/autorizaciones/{pk}/ficha/"


def test_el_fijo_lleva_nombres_cedula_y_foto_sin_telefono(almacen):
    cifrado, _ = cifrar_foto_documento(imagen())
    almacen.guardar("clave-secreta", cifrado)
    esperado, mime = descifrar_foto_documento(cifrado)
    pk = fila().pk
    respuesta = interno().get(url(pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 200, respuesta.json()
    cuerpo = respuesta.json()
    assert cuerpo["es_titular"] is False
    assert cuerpo["nombres"] == "Rosa" and cuerpo["numero_documento"] == cedula(1)
    assert cuerpo["foto_documento"]["tipo"] == mime
    assert base64.b64decode(cuerpo["foto_documento"]["contenido"]) == esperado
    assert "telefono" not in cuerpo and "correo" not in cuerpo and "foto_documento_key" not in cuerpo


def test_el_titular_no_lleva_foto(almacen):
    cuidador = Cuidador.objects.create(
        institucion_id=PLANTEL, tipo="FIJO", es_titular=True, perfil_id=10, cedula=cedula(2),
        nombres="Ana", apellidos="Paz", foto_documento_key="",
    )
    pk = _crear(cuidador, 5, 10, "APROBADA").pk
    cuerpo = interno().get(url(pk), {"institucion_id": PLANTEL}).json()
    assert cuerpo["es_titular"] is True and cuerpo["foto_documento"] is None
    assert cuerpo["numero_documento"] == cedula(2)


def test_la_firma_invalida_no_entrega_la_ficha(almacen):
    pk = fila().pk
    AutorizacionCuidador.objects.filter(pk=pk).update(estado="REVOCADO")
    respuesta = interno().get(url(pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 409
    assert "clave-secreta" not in respuesta.content.decode()


def test_sin_token_o_de_otro_plantel_no_entra():
    pk = fila().pk
    assert APIClient().get(url(pk), {"institucion_id": PLANTEL}).status_code == 401
    assert interno(token="equivocado").get(url(pk), {"institucion_id": PLANTEL}).status_code == 401
    assert interno().get(url(pk), {"institucion_id": 2}).status_code == 404


def test_token_vacio_rechaza_a_todos(settings):
    pk = fila().pk
    settings.INTERNAL_SERVICE_TOKEN = ""
    assert interno(token="token-interno-solo-para-pruebas-0123456789").get(
        url(pk), {"institucion_id": PLANTEL}
    ).status_code == 401
