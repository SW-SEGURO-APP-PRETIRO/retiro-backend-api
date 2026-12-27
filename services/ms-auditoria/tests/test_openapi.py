"""BE-4.7: el OpenAPI de ms-auditoria queda publicado y documenta como se autentica."""
import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_schema_se_publica_correctamente():
    respuesta = APIClient().get("/schema/")
    assert respuesta.status_code == 200


def test_schema_documenta_el_esquema_de_autenticacion_jwt():
    cuerpo = APIClient().get("/schema/").content.decode()
    assert "JWTAuth" in cuerpo
    assert "bearerFormat: JWT" in cuerpo


def test_docs_swagger_se_publican():
    respuesta = APIClient().get("/docs/")
    assert respuesta.status_code == 200
