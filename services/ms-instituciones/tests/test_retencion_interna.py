"""La purga de evidencia lee el plazo vigente. No se lleva el resto de la ficha del colegio."""
import pytest
from rest_framework.test import APIClient

from instituciones.models import Institucion

pytestmark = pytest.mark.django_db

TOKEN = "token-interno-ms-auth-instituciones-0123456789"


def _plantel(**extra):
    datos = {
        "nombre": "Unidad Educativa Montebello",
        "ruc": "1790012345001",
        "direccion": "Av. Montebello 100",
        "telefono": "022123456",
        "correo": "info@montebello.edu.ec",
        "responsable": "María López",
        "estado": Institucion.Estado.ACTIVA,
    }
    datos.update(extra)
    return Institucion.objects.create(**datos)


def test_retencion_interna_exige_el_token(settings):
    inst = _plantel()
    url = f"/api/v1/instituciones/internos/{inst.pk}/retencion/"
    settings.INTERNAL_SERVICE_TOKEN = TOKEN
    client = APIClient()
    assert client.get(url).status_code == 401
    assert client.get(url, HTTP_X_INTERNAL_SERVICE_TOKEN="otro").status_code == 401


@pytest.mark.parametrize("estado", list(Institucion.Estado))
def test_retencion_interna_devuelve_solo_el_plazo_y_la_zona(settings, estado):
    settings.INTERNAL_SERVICE_TOKEN = TOKEN
    inst = _plantel(estado=estado, retencion_foto_entrega_dias=120, zona_horaria="Pacific/Galapagos")
    resp = APIClient().get(
        f"/api/v1/instituciones/internos/{inst.pk}/retencion/",
        HTTP_X_INTERNAL_SERVICE_TOKEN=TOKEN,
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "retencion_foto_entrega_dias": 120,
        "zona_horaria": "Pacific/Galapagos",
    }


def test_retencion_interna_no_existe(settings):
    settings.INTERNAL_SERVICE_TOKEN = TOKEN
    resp = APIClient().get(
        "/api/v1/instituciones/internos/999999/retencion/",
        HTTP_X_INTERNAL_SERVICE_TOKEN=TOKEN,
    )
    assert resp.status_code == 404
    assert "detalle" in resp.json()
