"""Cuenta real del cuidador fijo (BE-2.4): adaptador hacia ms-identidades, perfil y aprobación HTTP."""
import json
from types import SimpleNamespace

import pytest
import urllib3
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from cuidadores import puertos, services
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from cuidadores.puertos import CuentaRechazada, CuentasHttp, CuentasSinConfigurar, ServicioNoDisponible
from cuidadores.services import CuentaNoCreada, activar_fijo
from cuidadores.validadores import validar_cedula_ec
from tests.conftest import OTRO_PLANTEL, PLANTEL, actor, cedula
from tests.test_api import URL, almacen, alta_fijo, cliente, padre, redis_falso, vinculados  # noqa: F401

__all__ = ["almacen", "redis_falso", "vinculados"]  # el almacén que la vista usa

pytestmark = pytest.mark.django_db

PERSONA = {"cedula": cedula(1), "nombres": "Rosa", "apellidos": "Mena", "correo": "rosa@example.com"}
CUENTA = {"perfil_id": 7, "rol": "CUIDADOR_FIJO", "institucion_id": PLANTEL}


class HttpFalso:
    def __init__(self, status=201, cuerpo=None, error=None):
        self.status, self.cuerpo, self.error, self.peticiones = status, cuerpo, error, []

    def request(self, metodo, url, **opciones):
        self.peticiones.append((metodo, url, opciones))
        if self.error:
            raise self.error
        datos = self.cuerpo if isinstance(self.cuerpo, bytes) else json.dumps(self.cuerpo).encode()
        return SimpleNamespace(status=self.status, data=datos)


def crear(http):
    cuentas = CuentasHttp("http://ms-identidades:8000/", "token-del-admin", timeout=2, http=http)
    return cuentas.crear_cuenta_fijo(institucion_id=PLANTEL, **PERSONA)


# --- CuentasHttp ---


def test_pide_la_cuenta_con_el_jwt_del_administrador_y_sin_el_plantel():
    http = HttpFalso(cuerpo=CUENTA)
    assert crear(http) == 7
    [(metodo, url, opciones)] = http.peticiones
    assert (metodo, url) == ("POST", "http://ms-identidades:8000/api/v1/identidades/cuidadores-fijos/")
    assert json.loads(opciones["body"]) == PERSONA
    assert opciones["headers"] == {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": "Bearer token-del-admin",
    }
    assert opciones["redirect"] is False
    assert (opciones["timeout"].connect_timeout, opciones["timeout"].read_timeout) == (2, 2)


@pytest.mark.parametrize("status", [200, 201])
def test_cuenta_creada_o_repetida_devuelve_el_perfil(status):
    assert crear(HttpFalso(status, CUENTA)) == 7


@pytest.mark.parametrize("status", [400, 409])
def test_datos_rechazados(status):
    with pytest.raises(CuentaRechazada):
        crear(HttpFalso(status, {"detalle": "no"}))


@pytest.mark.parametrize("status", [202, 204, 301, 302, 401, 403, 404, 500, 503])
def test_otro_codigo_falla_cerrado_aunque_traiga_una_cuenta(status):
    with pytest.raises(ServicioNoDisponible):
        crear(HttpFalso(status, CUENTA))


@pytest.mark.parametrize(
    "error",
    [
        urllib3.exceptions.ProtocolError("cortado"),
        urllib3.exceptions.ReadTimeoutError(None, "/", "tarde"),
        urllib3.exceptions.ConnectTimeoutError("tarde"),
        ConnectionRefusedError(),
        TimeoutError(),
    ],
)
def test_red_caida_o_timeout(error):
    with pytest.raises(ServicioNoDisponible):
        crear(HttpFalso(error=error))


@pytest.mark.parametrize(
    "cuerpo",
    [
        b"<html>",
        b"\xff",
        [CUENTA],
        None,
        {**CUENTA, "rol": "PADRE"},
        {"perfil_id": 7, "institucion_id": PLANTEL},
        {**CUENTA, "institucion_id": OTRO_PLANTEL},
        {**CUENTA, "institucion_id": True},  # True == 1 == PLANTEL
        {**CUENTA, "institucion_id": str(PLANTEL)},
        {"perfil_id": 7, "rol": "CUIDADOR_FIJO"},
    ],
)
def test_respuesta_invalida(cuerpo):
    with pytest.raises(ServicioNoDisponible):
        crear(HttpFalso(200, cuerpo))


def test_sin_url_no_hay_cuentas(settings):
    settings.MS_IDENTIDADES_URL = ""
    assert isinstance(puertos.cuentas("token"), CuentasSinConfigurar)


def test_con_url_usa_el_token_recibido_y_el_timeout_de_settings(settings):
    settings.MS_IDENTIDADES_URL = "http://ms-identidades:8000"
    settings.MS_IDENTIDADES_TIMEOUT_SECONDS = 3.5
    cuentas = puertos.cuentas("token-x")
    assert isinstance(cuentas, CuentasHttp)
    assert (cuentas._base_url, cuentas._token, cuentas._timeout) == ("http://ms-identidades:8000", "token-x", 3.5)


# --- Perfil que devuelve la cuenta ---


class Devuelve:
    def __init__(self, perfil_id):
        self.perfil_id = perfil_id

    def crear_cuenta_fijo(self, **datos):
        return self.perfil_id


def registrado(datos):
    return services.registrar_fijo(actor(), correo="rosa@example.com", **datos)


@pytest.mark.parametrize("perfil_id", [True, "7", 7.0, 0, -1, None])
def test_un_perfil_que_no_es_entero_positivo_no_se_guarda(datos, perfil_id):
    fijo = registrado(datos)
    with pytest.raises(CuentaNoCreada):
        activar_fijo(fijo.pk, cuentas=Devuelve(perfil_id))
    fijo.refresh_from_db()
    assert fijo.perfil_id is None
    assert PropuestaFijo.objects.get().correo_cifrado != ""  # se puede reintentar


def test_un_perfil_entero_se_guarda(datos):
    fijo = registrado(datos)
    assert activar_fijo(fijo.pk, cuentas=Devuelve(7)).perfil_id == 7
    fijo.refresh_from_db()
    assert fijo.perfil_id == 7


# --- Aprobar por HTTP, con un doble de ms-identidades ---


class Identidades:
    """Ocupa el lugar de `puertos.cuentas`: anota el token y falla mientras tenga un error."""

    def __init__(self, error=None):
        self.error, self.tokens, self.altas = error, [], []

    def __call__(self, token):
        self.tokens.append(token)
        return self

    def crear_cuenta_fijo(self, **datos):
        self.altas.append(datos)
        if self.error:
            raise self.error
        return 7


@pytest.fixture
def pendiente(vinculados):
    return padre().post(f"{URL}fijos/", alta_fijo(), format="multipart").json()["id"]


def aprobar(monkeypatch, pk, identidades):
    monkeypatch.setattr(puertos, "cuentas", identidades)
    admin = cliente()
    respuesta = admin.post(f"{URL}{pk}/aprobar/")
    assert identidades.tokens == [admin._credentials["HTTP_AUTHORIZATION"].removeprefix("Bearer ")]
    identidades.tokens.clear()
    return respuesta


def test_aprobar_pasa_el_jwt_recibido_y_guarda_el_perfil(monkeypatch, pendiente):
    identidades = Identidades()
    respuesta = aprobar(monkeypatch, pendiente, identidades)
    assert respuesta.status_code == 200, respuesta.json()
    assert Cuidador.objects.get().perfil_id == 7
    [alta] = identidades.altas
    assert (alta["institucion_id"], alta["correo"]) == (PLANTEL, "rosa@example.com")


def test_cuenta_rechazada_responde_409_y_queda_aprobada_sin_perfil(monkeypatch, pendiente):
    respuesta = aprobar(monkeypatch, pendiente, Identidades(CuentaRechazada("409")))
    assert respuesta.status_code == 409
    assert "pertenecen a otra cuenta" in respuesta.json()["detalle"]
    assert AutorizacionCuidador.objects.get().estado == "APROBADA"
    assert Cuidador.objects.get().perfil_id is None


def test_tras_un_503_repetir_la_aprobacion_crea_la_cuenta(monkeypatch, pendiente):
    identidades = Identidades(ServicioNoDisponible("caído"))
    assert aprobar(monkeypatch, pendiente, identidades).status_code == 503
    assert AutorizacionCuidador.objects.get().estado == "APROBADA"
    assert Cuidador.objects.get().perfil_id is None
    identidades.error = None
    assert aprobar(monkeypatch, pendiente, identidades).status_code == 200
    assert Cuidador.objects.get().perfil_id == 7
    assert identidades.altas[0] == identidades.altas[1]


# --- Otros ---


def test_otra_restriccion_al_registrar_conserva_el_integrity_error(datos, monkeypatch):
    def fallar(*args):
        raise IntegrityError("otra restricción")

    monkeypatch.setattr(services, "_guardar_con_foto", fallar)
    with pytest.raises(IntegrityError, match="otra restricción"):
        registrado(datos)


@pytest.mark.parametrize("valor", [None, 1234567890, cedula(1).encode()])
def test_una_cedula_que_no_es_texto_es_invalida(valor):
    with pytest.raises(ValidationError):
        validar_cedula_ec(valor)
