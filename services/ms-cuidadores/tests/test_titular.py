"""Pase del padre titular (#28): la cédula y los nombres salen de ms-identidades, nunca del cuerpo."""
import json
from types import SimpleNamespace

import pytest
import urllib3

from cuidadores import bloqueos as b
from cuidadores import puertos
from cuidadores.models import AutorizacionCuidador, Cuidador
from cuidadores.puertos import PadresHttp, PadresSinConfigurar, ServicioNoDisponible
from tests.conftest import ESTUDIANTE, PLANTEL, actor, cedula
from tests.test_api import INTERNA, PADRE, TITULAR, interno, redis_falso  # noqa: F401

PADRE_OK = {"perfil_id": 10, "usuario_id": 12, "cedula": cedula(50), "nombres": "Luis", "apellidos": "Mena"}
TOKEN = "token-de-servicio"


class HttpFalso:
    def __init__(self, status=200, cuerpo=None, error=None):
        self.status, self.cuerpo, self.error, self.peticiones = status, cuerpo, error, []

    def request(self, metodo, url, **opciones):
        self.peticiones.append((metodo, url, opciones))
        if self.error:
            raise self.error
        datos = self.cuerpo if isinstance(self.cuerpo, bytes) else json.dumps(self.cuerpo).encode()
        return SimpleNamespace(status=self.status, data=datos)


def consultar(http, perfil_id=10):
    cliente = PadresHttp("http://ms-identidades:8000/", TOKEN, timeout=2, http=http)
    return cliente.datos_padre(institucion_id=1, perfil_id=perfil_id)


# --- Cliente HTTP ---


def test_pregunta_con_el_token_de_servicio_y_el_plantel():
    http = HttpFalso(cuerpo=PADRE_OK)
    assert consultar(http) == {"cedula": cedula(50), "nombres": "Luis", "apellidos": "Mena"}
    [(metodo, url, opciones)] = http.peticiones
    assert (metodo, url) == ("GET", "http://ms-identidades:8000/api/v1/identidades/internos/padres/10/")
    assert opciones["fields"] == {"institucion_id": "1"}
    assert opciones["headers"]["X-Internal-Service-Token"] == TOKEN
    assert "Authorization" not in opciones["headers"]
    assert opciones["redirect"] is False
    assert (opciones["timeout"].connect_timeout, opciones["timeout"].read_timeout) == (2, 2)


def test_404_es_que_no_es_padre_del_plantel():
    assert consultar(HttpFalso(status=404, cuerpo={"detalle": "no"})) is None


@pytest.mark.parametrize("status", [201, 204, 301, 302, 400, 401, 403, 409, 429, 500, 502, 503])
def test_cualquier_otro_codigo_falla_cerrado(status):
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(status=status, cuerpo=PADRE_OK))


@pytest.mark.parametrize(
    "error", [urllib3.exceptions.ConnectTimeoutError(), urllib3.exceptions.ProtocolError(), OSError()]
)
def test_un_fallo_de_red_falla_cerrado(error):
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(error=error))


@pytest.mark.parametrize(
    "cuerpo",
    [
        b"no es json", b"\xff", None, [PADRE_OK], "texto",
        {**PADRE_OK, "perfil_id": "10"}, {**PADRE_OK, "perfil_id": 11}, {**PADRE_OK, "perfil_id": 10.0},
        {**PADRE_OK, "cedula": ""}, {**PADRE_OK, "cedula": 1700000001}, {**PADRE_OK, "cedula": None},
        {**PADRE_OK, "nombres": ""}, {**PADRE_OK, "apellidos": ["Mena"]},
        {k: v for k, v in PADRE_OK.items() if k != "cedula"},
        {k: v for k, v in PADRE_OK.items() if k != "perfil_id"},
    ],
)
def test_una_respuesta_inesperada_falla_cerrado(cuerpo):
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(cuerpo=cuerpo))


def test_true_no_vale_como_perfil_1():
    with pytest.raises(ServicioNoDisponible):
        consultar(HttpFalso(cuerpo={**PADRE_OK, "perfil_id": True}), perfil_id=1)


@pytest.mark.parametrize(("url", "token"), [("", TOKEN), ("http://ms-identidades:8000", ""), ("", "")])
def test_sin_url_o_sin_token_falla_cerrado(url, token, settings):
    settings.MS_IDENTIDADES_URL, settings.INTERNAL_SERVICE_TOKEN = url, token
    assert isinstance(puertos.padres(), PadresSinConfigurar)
    with pytest.raises(ServicioNoDisponible):
        puertos.padres().datos_padre(institucion_id=1, perfil_id=10)


def test_configurado_usa_el_cliente_http(settings):
    settings.MS_IDENTIDADES_URL = "http://ms-identidades:8000"
    assert isinstance(puertos.padres(), PadresHttp)


# --- Ruta interna ---


def nada_creado():
    return not Cuidador.objects.exists() and not AutorizacionCuidador.objects.exists()


@pytest.mark.django_db
def test_el_titular_se_crea_con_los_datos_de_ms_identidades_e_ignora_los_del_cuerpo(padres):
    ajeno = {**TITULAR, "cedula": cedula(99), "nombres": "Otra", "apellidos": "Persona", "es_titular": False}
    respuesta = interno().post(INTERNA, ajeno, format="json")
    assert respuesta.status_code == 200, respuesta.json()
    cuidador = Cuidador.objects.get()
    assert (cuidador.cedula, cuidador.nombres, cuidador.apellidos) == (cedula(50), "Luis", "Mena")
    assert (cuidador.es_titular, cuidador.perfil_id) == (True, PADRE)
    assert AutorizacionCuidador.objects.get().estado == "APROBADA"
    assert padres.consultas == [(PLANTEL, PADRE)]


@pytest.mark.django_db
def test_repetir_no_duplica(padres):
    primera, segunda = [interno().post(INTERNA, TITULAR, format="json") for _ in range(2)]
    assert (primera.status_code, segunda.status_code) == (200, 200)
    assert primera.json()["id"] == segunda.json()["id"]
    assert (Cuidador.objects.count(), AutorizacionCuidador.objects.count()) == (1, 1)


@pytest.mark.django_db
def test_quien_no_es_padre_del_plantel_recibe_409_y_no_se_crea_nada(padres):
    respuesta = interno().post(INTERNA, {**TITULAR, "institucion_id": 2}, format="json")
    assert respuesta.status_code == 409 and set(respuesta.json()) == {"detalle"}
    assert nada_creado()


@pytest.mark.django_db
def test_el_bloqueo_se_compara_con_la_cedula_de_ms_identidades(padres):
    b.bloquear(actor(rol="ADMIN_ESCOLAR"), estudiante_id=ESTUDIANTE, cedula=cedula(50), motivo="Orden")
    # Aunque el cuerpo traiga otra cédula, el bloqueo no se esquiva.
    respuesta = interno().post(INTERNA, {**TITULAR, "cedula": cedula(99)}, format="json")
    assert respuesta.status_code == 409
    assert nada_creado()


@pytest.mark.django_db
@pytest.mark.parametrize("fallo", [{"status": 500}, {"error": OSError()}, {"cuerpo": {**PADRE_OK, "perfil_id": 11}}])
def test_si_ms_identidades_no_responde_es_503_y_no_se_crea_nada(fallo, monkeypatch, settings):
    settings.MS_IDENTIDADES_URL = "http://ms-identidades:8000"
    http = HttpFalso(**fallo)
    monkeypatch.setattr(puertos, "_pool", lambda: http)
    respuesta = interno().post(INTERNA, TITULAR, format="json")
    assert respuesta.status_code == 503, respuesta.json()
    assert len(http.peticiones) == 1 and nada_creado()


@pytest.mark.django_db
def test_sin_ms_identidades_configurado_es_503(settings):
    settings.MS_IDENTIDADES_URL = ""
    assert interno().post(INTERNA, TITULAR, format="json").status_code == 503
    assert nada_creado()
