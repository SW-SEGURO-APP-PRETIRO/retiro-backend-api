"""Helpers de core/views.py que no dependen de autenticación ni de la base de datos."""
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from core.views import _institucion_id_de_query

_factory = APIRequestFactory()


def _request(**params):
    return Request(_factory.get("/cualquiera/", params))


def test_institucion_id_ausente_devuelve_none_sin_error():
    valor, error = _institucion_id_de_query(_request())
    assert valor is None
    assert error is None


def test_institucion_id_numerico_se_convierte_a_entero():
    valor, error = _institucion_id_de_query(_request(institucion_id="4"))
    assert valor == 4
    assert error is None


def test_institucion_id_no_numerico_devuelve_400_en_vez_de_explotar():
    """Fix: antes `int(institucion_id)` sin manejar lanzaba ValueError (500)."""
    valor, error = _institucion_id_de_query(_request(institucion_id="abc"))
    assert valor is None
    assert error is not None
    assert error.status_code == 400
