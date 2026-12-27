"""Pruebas HTTP con tokens RS256 firmados, según contracts/jwt.md."""
import time
import uuid

import jwt
import pytest
from django.conf import settings
from rest_framework.test import APIClient

from identidades import services
from identidades.models import MembresiaInstitucion
from shared import jwt_auth
from tests.conftest import OTRO_PLANTEL, PLANTEL, crear_membresia, crear_perfil

pytestmark = pytest.mark.django_db

URL = "/api/v1/identidades/membresias/"
MI_PERFIL = "/api/v1/identidades/mi-perfil/"
GUARDIA = {
    "usuario_id": 20,
    "rol": "GUARDIA",
    "puerta_id": 3,
    "hora_inicio": "07:00",
    "hora_fin": "14:00",
    "dias_semana": [1, 2, 3, 4, 5],
}


class RedisFalso:
    def __init__(self):
        self.revocados = set()

    def exists(self, clave):
        # shared.jwt_auth guarda una clave por token revocado: jti_revocado:<jti>.
        return int(clave.startswith("jti_revocado:") and clave.removeprefix("jti_revocado:") in self.revocados)


@pytest.fixture(autouse=True)
def redis_falso(monkeypatch):
    falso = RedisFalso()
    monkeypatch.setattr(jwt_auth, "_redis", falso)
    return falso


def token(usuario_id=10, rol="ADMIN_ESCOLAR", institucion_id=PLANTEL, step_up=True, **extra):
    ahora = int(time.time())
    claims = {
        "sub": str(usuario_id),
        "perfil_id": "1",
        "rol": rol,
        "institucion_id": institucion_id,
        "token_type": "access",
        "jti": str(uuid.uuid4()),
        "iat": ahora,
        "exp": ahora + (300 if step_up else 900),
        "step_up": step_up,
        **extra,
    }
    return jwt.encode(claims, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")


def cliente(**claims):
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token(**claims)}")
    return api


# --- Autenticación ---


def test_health_es_publico():
    assert APIClient().get("/health").json() == {"estado": "ok", "servicio": "ms-identidades"}


@pytest.mark.parametrize("ruta", [URL, MI_PERFIL])
def test_sin_token_responde_401(ruta):
    respuesta = APIClient().get(ruta)
    assert respuesta.status_code == 401
    assert set(respuesta.json()) == {"detalle"}


@pytest.mark.parametrize("claims", [{"token_type": "refresh"}, {"exp": 1}, {"sub": "abc"}, {"sub": "²"}])
def test_token_invalido_responde_401(claims):
    assert cliente(**claims).get(MI_PERFIL).status_code == 401


def test_token_revocado_responde_401(admin, redis_falso):
    redis_falso.revocados.add("cerrado")
    assert cliente(jti="cerrado").get(URL).status_code == 401


# --- Permisos ---


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "PADRE", "GUARDIA", "CUIDADOR_FIJO"])
def test_otros_roles_reciben_403_en_todas_las_rutas(admin, rol):
    crear_perfil(20)
    membresia = crear_membresia(30, "CUIDADOR_FIJO")
    api = cliente(usuario_id=99, rol=rol, institucion_id=None if rol == "ADMIN_SISTEMA" else PLANTEL)
    respuestas = [
        api.get(URL),
        api.get(f"{URL}{membresia.pk}/"),
        api.post(URL, {"usuario_id": 20, "rol": "CUIDADOR_FIJO"}, format="json"),
        api.post(f"{URL}{membresia.pk}/desactivar/"),
        api.post(f"{URL}{membresia.pk}/reactivar/"),
    ]
    assert [r.status_code for r in respuestas] == [403] * 5


def test_sin_step_up_se_puede_leer_pero_no_modificar(admin):
    crear_perfil(20)
    membresia = crear_membresia(30, "CUIDADOR_FIJO")
    api = cliente(step_up=False)
    assert api.get(URL).status_code == 200
    assert api.get(f"{URL}{membresia.pk}/").status_code == 200
    assert api.post(URL, {"usuario_id": 20, "rol": "CUIDADOR_FIJO"}, format="json").status_code == 403
    assert api.post(f"{URL}{membresia.pk}/desactivar/").status_code == 403
    assert api.post(f"{URL}{membresia.pk}/reactivar/").status_code == 403


def test_admin_desactivado_con_token_vigente_no_puede_ni_leer(admin):
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    assert cliente(usuario_id=11).get(URL).status_code == 403


# --- Listar y ver ---


def test_lista_solo_el_plantel_del_token_con_nombres(admin):
    crear_perfil(20, nombres="Luis", apellidos="Mora")
    crear_membresia(20, "CUIDADOR_FIJO")
    crear_membresia(21, "PADRE", institucion_id=OTRO_PLANTEL)
    cuerpo = cliente().get(URL, {"institucion_id": OTRO_PLANTEL}).json()
    assert cuerpo["count"] == 2
    assert {fila["institucion_id"] for fila in cuerpo["results"]} == {PLANTEL}
    assert (cuerpo["results"][1]["nombres"], cuerpo["results"][1]["apellidos"]) == ("Luis", "Mora")
    assert not {"cedula", "telefono", "foto_documento_key"} & set(cuerpo["results"][1])


def test_la_membresia_trae_el_pk_del_perfil_o_null(admin):
    perfil = crear_perfil(20)
    con_perfil = crear_membresia(20, "PADRE")
    sin_perfil = crear_membresia(21, "PADRE")  # fila directa: la cuenta no tiene perfil
    api = cliente()
    filas = {fila["id"]: fila for fila in api.get(URL, {"rol": "PADRE"}).json()["results"]}
    for membresia, esperado in ((con_perfil, perfil.pk), (sin_perfil, None)):
        assert filas[membresia.pk]["perfil_id"] == esperado
        assert api.get(f"{URL}{membresia.pk}/").json()["perfil_id"] == esperado
    assert perfil.pk != perfil.usuario_id


def test_alta_baja_y_reactivacion_traen_el_pk_del_perfil(admin):
    perfil = crear_perfil(20)
    api = cliente()
    alta = api.post(URL, GUARDIA, format="json").json()
    ruta = f"{URL}{alta['id']}/"
    baja = api.post(f"{ruta}desactivar/").json()
    reactivada = api.post(f"{ruta}reactivar/").json()
    assert [r["perfil_id"] for r in (alta, baja, reactivada)] == [perfil.pk] * 3


def test_filtros_y_paginacion(admin):
    crear_membresia(20, "PADRE")
    crear_membresia(21, "PADRE", estado="INACTIVA")
    api = cliente()
    assert api.get(URL, {"rol": "PADRE"}).json()["count"] == 2
    assert api.get(URL, {"rol": "PADRE", "estado": "INACTIVA"}).json()["results"][0]["usuario_id"] == 21
    assert len(api.get(URL, {"page_size": 1}).json()["results"]) == 1
    assert "rol" in api.get(URL, {"rol": "OTRO"}).json()
    assert api.get(URL, {"estado": "OTRO"}).status_code == 400
    assert api.get(URL, {"page": 99}).status_code == 404


def test_listar_no_hace_una_consulta_por_fila(admin, django_assert_num_queries):
    for usuario_id in range(20, 30):
        crear_perfil(usuario_id)
        crear_membresia(usuario_id, "CUIDADOR_FIJO")
    api = cliente()
    with django_assert_num_queries(4):  # administrador activo, total, página y perfiles
        assert len(api.get(URL).json()["results"]) == 11


def test_membresia_de_otro_plantel_responde_404(admin):
    ajena = crear_membresia(30, "PADRE", institucion_id=OTRO_PLANTEL)
    api = cliente()
    for respuesta in (
        api.get(f"{URL}{ajena.pk}/"),
        api.post(f"{URL}{ajena.pk}/desactivar/"),
        api.post(f"{URL}{ajena.pk}/reactivar/"),
    ):
        assert respuesta.status_code == 404
        assert set(respuesta.json()) == {"detalle"}


# --- Alta, baja y reactivación ---


def test_alta_de_guardia_devuelve_puerta_y_jornada(admin):
    crear_perfil(20)
    respuesta = cliente().post(URL, GUARDIA, format="json")
    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert (cuerpo["puerta_id"], cuerpo["hora_inicio"], cuerpo["hora_fin"]) == (3, "07:00:00", "14:00:00")
    assert cuerpo["dias_semana"] == [1, 2, 3, 4, 5]
    assert (cuerpo["institucion_id"], cuerpo["estado"]) == (PLANTEL, "ACTIVA")


def test_el_cuerpo_no_cambia_plantel_ni_estado(admin):
    crear_perfil(20)
    datos = {"usuario_id": 20, "rol": "CUIDADOR_FIJO", "institucion_id": OTRO_PLANTEL, "estado": "INACTIVA"}
    assert cliente().post(URL, datos, format="json").status_code == 201
    membresia = MembresiaInstitucion.objects.get(usuario_id=20)
    assert (membresia.institucion_id, membresia.estado) == (PLANTEL, "ACTIVA")


@pytest.mark.parametrize(
    "cambio, campo",
    [
        ({"rol": "ADMIN_SISTEMA"}, "rol"),
        ({"usuario_id": 0}, "usuario_id"),
        ({"usuario_id": 2**70}, "usuario_id"),
        ({"usuario_id": 999}, "usuario_id"),
        ({"puerta_id": None}, "puerta_id"),
        ({"hora_fin": "06:00"}, "hora_fin"),
        ({"hora_inicio": "25:00"}, "hora_inicio"),
        ({"dias_semana": []}, "dias_semana"),
        ({"dias_semana": [8]}, "dias_semana"),
        ({"dias_semana": [1, 1]}, "dias_semana"),
        ({"rol": "PADRE"}, "puerta_id"),
    ],
)
def test_alta_invalida_responde_400_con_el_campo(admin, cambio, campo):
    crear_perfil(20)
    respuesta = cliente().post(URL, {**GUARDIA, **cambio}, format="json")
    assert respuesta.status_code == 400
    assert campo in respuesta.json()


def test_ciclo_completo_y_conflictos(admin):
    crear_perfil(20)
    api = cliente()
    ruta = f"{URL}{api.post(URL, GUARDIA, format='json').json()['id']}/"
    assert api.post(URL, GUARDIA, format="json").status_code == 409
    assert api.post(f"{ruta}reactivar/").status_code == 409

    assert api.post(f"{ruta}desactivar/").json()["estado"] == "INACTIVA"
    assert api.get(ruta).json()["estado"] == "INACTIVA"
    conflicto = api.post(f"{ruta}desactivar/")
    assert conflicto.status_code == 409
    assert set(conflicto.json()) == {"detalle"}

    reactivada = api.post(f"{ruta}reactivar/").json()
    assert (reactivada["estado"], reactivada["puerta_id"]) == ("ACTIVA", 3)


def test_ultimo_admin_responde_409(admin):
    propia = MembresiaInstitucion.objects.get(usuario_id=10)
    assert cliente().post(f"{URL}{propia.pk}/desactivar/").status_code == 409


# --- Mi perfil ---


def test_mi_perfil_de_guardia_trae_su_jornada(admin):
    crear_perfil(20, foto_documento_key="perfiles/20.enc")
    cliente().post(URL, GUARDIA, format="json")
    cuerpo = cliente(usuario_id=20, rol="GUARDIA", step_up=False).get(MI_PERFIL).json()
    assert cuerpo["usuario_id"] == 20
    assert (cuerpo["membresia"]["puerta_id"], cuerpo["membresia"]["dias_semana"]) == (3, [1, 2, 3, 4, 5])
    assert "perfiles/20.enc" not in str(cuerpo)


def test_mi_perfil_no_trae_una_membresia_inactiva():
    crear_perfil(20)
    crear_membresia(20, "CUIDADOR_FIJO", estado="INACTIVA")
    assert cliente(usuario_id=20, rol="CUIDADOR_FIJO").get(MI_PERFIL).json()["membresia"] is None


def test_mi_perfil_de_admin_sistema_no_tiene_membresia():
    crear_perfil(1)
    cuerpo = cliente(usuario_id=1, rol="ADMIN_SISTEMA", institucion_id=None).get(MI_PERFIL).json()
    assert cuerpo["membresia"] is None


def test_mi_perfil_sin_registro_responde_404():
    assert cliente(usuario_id=77, rol="PADRE").get(MI_PERFIL).status_code == 404


def test_desactivar_por_http_publica_con_actor_e_ip(admin, monkeypatch, django_capture_on_commit_callbacks):
    crear_perfil(20)
    membresia = crear_membresia(20, "CUIDADOR_FIJO")
    eventos = []
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: eventos.append(evento))
    with django_capture_on_commit_callbacks(execute=True):
        respuesta = cliente().post(f"{URL}{membresia.pk}/desactivar/", REMOTE_ADDR="190.12.3.4")
    assert respuesta.status_code == 200
    [evento] = eventos
    assert (evento["tipo"], evento["actor_id"], evento["ip_origen"]) == ("membresia.desactivada", 10, "190.12.3.4")


def test_tamano_de_pagina_configurable(admin, settings):
    for usuario_id in (20, 21, 22):
        crear_perfil(usuario_id)
        crear_membresia(usuario_id, "CUIDADOR_FIJO")
    settings.PAGINACION_TAMANO = 2
    settings.PAGINACION_MAXIMO = 3
    api = cliente()
    assert len(api.get(URL).json()["results"]) == 2
    assert len(api.get(URL, {"page_size": 50}).json()["results"]) == 3
