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


def test_admin_sistema_recibe_403_en_endpoints_de_chat():
    from rest_framework.test import force_authenticate

    from core.views import SalaChatListCreateView, UsuariosConectadosView

    class _Admin:
        is_authenticated = True
        id = "9"
        rol = "ADMIN_SISTEMA"
        institucion_id = None

    req_salas = _factory.get("/api/v1/chat/salas/")
    force_authenticate(req_salas, user=_Admin())
    assert SalaChatListCreateView.as_view()(req_salas).status_code == 403

    req_conectados = _factory.get("/api/v1/chat/conectados/?institucion_id=4")
    force_authenticate(req_conectados, user=_Admin())
    assert UsuariosConectadosView.as_view()(req_conectados).status_code == 403
