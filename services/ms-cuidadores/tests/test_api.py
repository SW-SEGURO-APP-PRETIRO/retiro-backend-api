"""Pruebas HTTP con tokens RS256 firmados, según contracts/jwt.md."""
import time
import uuid
from datetime import timedelta

import jwt
import pytest
from django.conf import settings
from django.utils import timezone
from rest_framework.test import APIClient

from cuidadores.autorizaciones import _crear, autorizar_titular
from cuidadores.models import AutorizacionCuidador, Cuidador
from shared import jwt_auth
from tests.conftest import OTRO_PLANTEL, PLANTEL, cedula

pytestmark = pytest.mark.django_db

URL = "/api/v1/cuidadores/autorizaciones/"
PADRE = 10
OTRO_PADRE = 11
PERFIL_FIJO = 77


class RedisFalso:
    def __init__(self):
        self.revocados = set()

    def sismember(self, clave, valor):
        return clave == "jti_revocados" and valor in self.revocados


@pytest.fixture(autouse=True)
def redis_falso(monkeypatch):
    falso = RedisFalso()
    monkeypatch.setattr(jwt_auth, "_redis", falso)
    return falso


def cliente(rol="ADMIN_ESCOLAR", perfil_id=1, institucion_id=PLANTEL, step_up=True, claims=None):
    ahora = int(time.time())
    contenido = {
        "sub": "500",
        "perfil_id": str(perfil_id),
        "rol": rol,
        "institucion_id": institucion_id,
        "token_type": "access",
        "jti": str(uuid.uuid4()),
        "iat": ahora,
        "exp": ahora + 300,
        "step_up": step_up,
        **(claims or {}),
    }
    token = jwt.encode(contenido, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def padre(perfil_id=PADRE, **extra):
    return cliente(rol="PADRE", perfil_id=perfil_id, **extra)


def fila(numero=1, estado="APROBADA", tipo="FIJO", por=PADRE, estudiante_id=5, institucion_id=PLANTEL, **rango):
    perfil = PERFIL_FIJO + numero - 1 if tipo == "FIJO" and estado != "PENDIENTE" else None
    cuidador = Cuidador.objects.create(
        institucion_id=institucion_id, tipo=tipo, perfil_id=perfil, cedula=cedula(numero),
        nombres="Rosa", apellidos="Mena", foto_documento_key="clave-secreta",
    )
    return _crear(cuidador, estudiante_id, por, estado, **rango)


def ids(respuesta):
    assert respuesta.status_code == 200, respuesta.json()
    return [item["id"] for item in respuesta.json()["results"]]


# --- Autenticación y permisos ---


def test_sin_token_responde_401():
    respuesta = APIClient().get(URL)
    assert respuesta.status_code == 401
    assert set(respuesta.json()) == {"detalle"}


@pytest.mark.parametrize(
    "claims",
    [{"token_type": "refresh"}, {"exp": 1}, {"sub": "abc"}, {"perfil_id": "²"}, {"perfil_id": None}, {"perfil_id": 1}],
)
def test_token_invalido_responde_401(claims):
    assert cliente(claims=claims).get(URL).status_code == 401


def test_token_revocado_responde_401(redis_falso):
    redis_falso.revocados.add("cerrado")
    assert cliente(claims={"jti": "cerrado"}).get(URL).status_code == 401


@pytest.mark.parametrize(("rol", "plantel"), [("ADMIN_SISTEMA", None), ("GUARDIA", PLANTEL)])
def test_roles_sin_acceso_reciben_403(rol, plantel):
    pk = fila().pk
    api = cliente(rol=rol, institucion_id=plantel)
    respuestas = [
        api.get(URL),
        api.get(f"{URL}{pk}/"),
        api.post(f"{URL}{pk}/rechazar/"),
        api.post(f"{URL}{pk}/revocar/"),
    ]
    assert [r.status_code for r in respuestas] == [403] * 4


def test_un_padre_no_rechaza_y_un_fijo_solo_lee():
    pendiente, aprobada = fila(1, "PENDIENTE"), fila(2)
    fijo = cliente(rol="CUIDADOR_FIJO", perfil_id=PERFIL_FIJO + 1)
    assert padre().post(f"{URL}{pendiente.pk}/rechazar/").status_code == 403
    assert fijo.post(f"{URL}{aprobada.pk}/revocar/").status_code == 403


def test_leer_no_exige_step_up_y_modificar_si():
    pendiente, aprobada = fila(1, "PENDIENTE"), fila(2)
    api = cliente(step_up=False)
    assert len(ids(api.get(URL))) == 2
    assert api.get(f"{URL}{aprobada.pk}/").status_code == 200
    assert api.post(f"{URL}{pendiente.pk}/rechazar/").status_code == 403
    assert api.post(f"{URL}{aprobada.pk}/revocar/").status_code == 403
    assert padre(step_up=False).post(f"{URL}{aprobada.pk}/revocar/").status_code == 403


# --- Quién ve qué ---


def test_cada_rol_ve_solo_lo_suyo():
    mia = fila(1)
    ajena = fila(2, por=OTRO_PADRE)
    pendiente = fila(3, "PENDIENTE")
    otro_plantel = fila(1, institucion_id=OTRO_PLANTEL)
    casos = [
        (cliente(), {mia.pk, ajena.pk, pendiente.pk}),
        (padre(), {mia.pk, pendiente.pk}),
        (cliente(rol="CUIDADOR_FIJO", perfil_id=PERFIL_FIJO), {mia.pk}),
        (cliente(institucion_id=OTRO_PLANTEL), {otro_plantel.pk}),
    ]
    for api, esperadas in casos:
        assert set(ids(api.get(URL))) == esperadas
        for pk in (mia.pk, ajena.pk, pendiente.pk, otro_plantel.pk):
            assert api.get(f"{URL}{pk}/").status_code == (200 if pk in esperadas else 404)


def test_el_fijo_no_ve_solicitudes_pendientes_sobre_el():
    aprobada = fila(1)
    _crear(aprobada.cuidador, 6, OTRO_PADRE, "PENDIENTE")
    revocada = _crear(aprobada.cuidador, 7, OTRO_PADRE, "REVOCADA")
    api = cliente(rol="CUIDADOR_FIJO", perfil_id=PERFIL_FIJO)
    assert ids(api.get(URL)) == [revocada.pk, aprobada.pk]


def test_el_padre_ve_su_propio_pase():
    pase = autorizar_titular(
        institucion_id=PLANTEL, estudiante_id=5, perfil_id=PADRE, cedula=cedula(50), nombres="Luis", apellidos="Mena"
    )
    assert ids(padre().get(URL)) == [pase.pk]


# --- Listado y detalle ---


def test_filtros():
    pendiente = fila(1, "PENDIENTE")
    hoy = timezone.localdate()
    temporal = fila(2, tipo="TEMPORAL", estudiante_id=6, fecha_inicio=hoy, fecha_fin=hoy)
    api = cliente()
    assert ids(api.get(URL, {"estado": "PENDIENTE"})) == [pendiente.pk]
    assert ids(api.get(URL, {"tipo": "TEMPORAL"})) == [temporal.pk]
    assert ids(api.get(URL, {"estudiante_id": 6})) == [temporal.pk]
    assert ids(api.get(URL, {"estudiante_id": 6, "estado": "PENDIENTE"})) == []


@pytest.mark.parametrize(("campo", "valor"), [("estado", "OTRO"), ("tipo", "OTRO"), ("estudiante_id", "x")])
def test_filtro_invalido_responde_400(campo, valor):
    respuesta = cliente().get(URL, {campo: valor})
    assert respuesta.status_code == 400
    assert list(respuesta.json()) == [campo]


def test_paginacion_de_la_mas_reciente_a_la_mas_antigua(django_assert_num_queries):
    creadas = [fila(numero).pk for numero in range(1, 4)]
    with django_assert_num_queries(2):  # el total y la página: sin una consulta por cuidador
        respuesta = cliente().get(URL, {"page_size": 2})
    assert respuesta.json()["count"] == 3
    assert ids(respuesta) == creadas[:0:-1]
    assert cliente().get(URL, {"page": 9}).status_code == 404


def test_no_expone_datos_internos():
    aprobada = fila()
    lista = cliente().get(URL).json()["results"][0]
    detalle = cliente().get(f"{URL}{aprobada.pk}/").json()
    assert "cedula" not in lista["cuidador"]
    assert detalle["cuidador"]["cedula"] == cedula(1)
    assert "clave-secreta" not in str(detalle)
    assert aprobada.firma_hmac not in str(detalle)


def test_vigente():
    ayer = timezone.localdate() - timedelta(days=1)
    esperado = {
        fila(1).pk: True,
        fila(2, "PENDIENTE").pk: False,
        fila(3, tipo="TEMPORAL", fecha_inicio=ayer, fecha_fin=ayer).pk: False,
        fila(4, tipo="TEMPORAL", fecha_inicio=ayer, fecha_fin=timezone.localdate()).pk: True,
    }
    alterada = fila(5, "PENDIENTE")
    AutorizacionCuidador.objects.filter(pk=alterada.pk).update(estado="APROBADA")
    esperado[alterada.pk] = False
    assert {item["id"]: item["vigente"] for item in cliente().get(URL).json()["results"]} == esperado


# --- Rechazar y revocar ---


def test_rechazar():
    ruta = f"{URL}{fila(estado='PENDIENTE').pk}/rechazar/"
    largo = cliente().post(ruta, {"motivo_rechazo": "x" * 256}, format="json")
    assert (largo.status_code, list(largo.json())) == (400, ["motivo_rechazo"])
    respuesta = cliente().post(ruta, {"motivo_rechazo": "Documento ilegible"}, format="json")
    assert respuesta.status_code == 200
    assert (respuesta.json()["estado"], respuesta.json()["motivo_rechazo"]) == ("RECHAZADA", "Documento ilegible")
    assert cliente().post(ruta).status_code == 409


def test_rechazar_sin_motivo():
    assert cliente().post(f"{URL}{fila(estado='PENDIENTE').pk}/rechazar/").status_code == 200


def test_revocan_el_colegio_y_quien_la_solicito():
    for numero, api in enumerate((cliente(), padre()), start=1):
        ruta = f"{URL}{fila(numero).pk}/revocar/"
        respuesta = api.post(ruta)
        assert respuesta.status_code == 200
        assert (respuesta.json()["estado"], respuesta.json()["vigente"]) == ("REVOCADA", False)
        assert api.post(ruta).status_code == 409


def test_no_se_revoca_lo_ajeno():
    pk = fila().pk
    assert padre(OTRO_PADRE).post(f"{URL}{pk}/revocar/").status_code == 404
    assert cliente(institucion_id=OTRO_PLANTEL).post(f"{URL}{pk}/revocar/").status_code == 404
    assert AutorizacionCuidador.objects.get().estado == "APROBADA"


def test_firma_alterada_responde_409():
    aprobada = fila()
    AutorizacionCuidador.objects.update(estudiante_id=99)
    respuesta = cliente().post(f"{URL}{aprobada.pk}/revocar/")
    assert respuesta.status_code == 409
    assert "integridad" in respuesta.json()["detalle"]


def test_solo_acepta_json():
    ruta = f"{URL}{fila(estado='PENDIENTE').pk}/rechazar/"
    assert cliente().post(ruta, {"motivo_rechazo": "x"}, format="multipart").status_code == 415
