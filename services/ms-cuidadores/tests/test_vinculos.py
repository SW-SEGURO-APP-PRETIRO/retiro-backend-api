"""Cliente de vínculos hacia ms-estudiantes: cualquier fallo deniega."""
import json
from types import SimpleNamespace

import pytest
import urllib3

from cuidadores import puertos
from cuidadores.puertos import ServicioNoDisponible, VinculosHttp

VINCULO = {"id": 1, "institucion_id": 1, "padre_perfil_id": 10, "estudiante_id": 5, "vigente": True}


class HttpFalso:
    def __init__(self, status=200, cuerpo=None, error=None):
        self.status, self.cuerpo, self.error, self.peticiones = status, cuerpo, error, []

    def request(self, metodo, url, **opciones):
        self.peticiones.append((metodo, url, opciones))
        if self.error:
            raise self.error
        datos = self.cuerpo if isinstance(self.cuerpo, bytes) else json.dumps(self.cuerpo).encode()
        return SimpleNamespace(status=self.status, data=datos)


def consultar(http):
    cliente = VinculosHttp("http://ms-estudiantes:8000/", "token-del-padre", timeout=2, http=http)
    return cliente.es_representante(institucion_id=1, perfil_id=10, estudiante_id=5)


def test_pregunta_con_el_jwt_del_padre():
    http = HttpFalso(cuerpo=[VINCULO])
    assert consultar(http) is True
    [(metodo, url, opciones)] = http.peticiones
    assert (metodo, url) == ("GET", "http://ms-estudiantes:8000/api/v1/estudiantes/relaciones-padre-estudiante/")
    assert opciones["fields"] == {"estudiante_id": "5"}
    assert opciones["headers"]["Authorization"] == "Bearer token-del-padre"
    assert opciones["redirect"] is False


@pytest.mark.parametrize(
    "cuerpo",
    [
        [],
        [{**VINCULO, "vigente": False}],
        [{**VINCULO, "padre_perfil_id": 11}],
        [{**VINCULO, "estudiante_id": 6}],
        [{**VINCULO, "institucion_id": 2}],
        [{**VINCULO, "padre_perfil_id": "10"}],
        [{**VINCULO, "vigente": "true"}],
        [{**VINCULO, "estudiante_id": True}],
        ["texto"],
    ],
)
def test_sin_un_vinculo_exacto_no_representa(cuerpo):
    assert consultar(HttpFalso(cuerpo=cuerpo)) is False


@pytest.mark.parametrize("status", [301, 401, 403, 404, 500, 503])
def test_cualquier_otra_respuesta_falla_cerrado(status):
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(status=status, cuerpo=[VINCULO]))


@pytest.mark.parametrize("cuerpo", [b"no es json", b"\xff", {"results": [VINCULO]}, None])
def test_una_respuesta_inesperada_falla_cerrado(cuerpo):
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(cuerpo=cuerpo))


@pytest.mark.parametrize("error", [urllib3.exceptions.ReadTimeoutError(None, "/", "lento"), ConnectionRefusedError()])
def test_sin_respuesta_falla_cerrado(error):
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(error=error))


def test_sin_url_configurada_falla_cerrado(settings):
    settings.MS_ESTUDIANTES_URL = ""
    with pytest.raises(ServicioNoDisponible):
        puertos.vinculos("token").es_representante(institucion_id=1, perfil_id=10, estudiante_id=5)


def test_con_url_usa_el_cliente_http(settings):
    settings.MS_ESTUDIANTES_URL = "http://ms-estudiantes:8000"
    assert isinstance(puertos.vinculos("token"), VinculosHttp)
