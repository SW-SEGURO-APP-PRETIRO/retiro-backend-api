"""Rutas `/internos/`: las usa `ms-auth`, sin JWT."""
import pytest
from django.conf import settings
from django.db import IntegrityError
from rest_framework.test import APIClient

from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import ConflictoMembresia, alta_membresia, reactivar_membresia
from tests.conftest import OTRO_PLANTEL, PLANTEL, cedula, crear_membresia, crear_perfil
from tests.test_api import cliente as cliente_jwt

pytestmark = pytest.mark.django_db

BASE = "/api/v1/identidades/internos/"
PERFILES = f"{BASE}perfiles/"
ALTA = {
    "usuario_id": 12,
    "institucion_id": PLANTEL,
    "rol": "ADMIN_ESCOLAR",
    "cedula": cedula(12),
    "nombres": "Rosa",
    "apellidos": "Mena",
    "telefono": "",
}
GLOBAL = {**ALTA, "rol": "ADMIN_SISTEMA", "institucion_id": None}


def contexto(usuario_id):
    return f"{BASE}usuarios/{usuario_id}/contexto/"


@pytest.fixture
def interno():
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=settings.INTERNAL_SERVICE_TOKEN)
    return api


def filas():
    return PerfilPersona.objects.count(), MembresiaInstitucion.objects.count()


# --- Quién entra ---


def _las_tres(api):
    return [api.get(contexto(12)), api.post(PERFILES, ALTA, format="json"), api.delete(f"{PERFILES}12/")]


@pytest.mark.parametrize("token", [None, "", "otro-token", "ñ"])
def test_sin_el_token_del_servicio_no_entra_nadie(token):
    crear_perfil(12)
    api = APIClient()
    if token is not None:
        api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token)
    assert [r.status_code for r in _las_tres(api)] == [401, 401, 401]
    assert filas() == (1, 0)


@pytest.mark.parametrize("enviado", ["", "cualquiera"])
def test_con_el_token_sin_configurar_tampoco(settings, enviado):
    settings.INTERNAL_SERVICE_TOKEN = ""
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=enviado)
    assert [r.status_code for r in _las_tres(api)] == [401, 401, 401]


def test_el_jwt_de_una_persona_no_abre_estas_rutas(admin):
    assert [r.status_code for r in _las_tres(cliente_jwt())] == [401, 401, 401]


def test_el_token_interno_no_abre_las_rutas_de_las_personas(interno):
    assert interno.get("/api/v1/identidades/membresias/").status_code == 401


# --- Contexto ---


def test_contexto_solo_trae_membresias_activas(interno):
    perfil = crear_perfil(12)
    crear_membresia(12, "PADRE", OTRO_PLANTEL, estado="INACTIVA")
    assert interno.get(contexto(12)).json() == {"perfil_id": perfil.pk, "membresias": []}
    crear_membresia(12, "ADMIN_ESCOLAR")
    assert interno.get(contexto(12)).json() == {
        "perfil_id": perfil.pk,
        "membresias": [{"rol": "ADMIN_ESCOLAR", "institucion_id": PLANTEL}],
    }


def test_contexto_sin_perfil_es_404(interno):
    respuesta = interno.get(contexto(99))
    assert respuesta.status_code == 404 and set(respuesta.json()) == {"detalle"}


# --- Crear ---


def test_crea_perfil_y_membresia_y_repetirla_no_duplica(interno):
    primera = interno.post(PERFILES, ALTA, format="json")
    segunda = interno.post(PERFILES, ALTA, format="json")
    assert (primera.status_code, segunda.status_code) == (201, 201)
    assert primera.json() == segunda.json() == {"perfil_id": PerfilPersona.objects.get().pk}
    membresia = MembresiaInstitucion.objects.get()
    assert (membresia.usuario_id, membresia.institucion_id, membresia.rol) == (12, PLANTEL, "ADMIN_ESCOLAR")


def test_admin_sistema_solo_guarda_el_perfil(interno):
    assert interno.post(PERFILES, GLOBAL, format="json").status_code == 201
    assert interno.post(PERFILES, GLOBAL, format="json").status_code == 201
    assert filas() == (1, 0)
    assert interno.get(contexto(12)).json()["membresias"] == []


@pytest.mark.parametrize(
    "cambio",
    [
        {"usuario_id": 13},  # la cédula es de otra cuenta
        {"cedula": cedula(13)},  # la cuenta ya tiene otra cédula
        {"institucion_id": OTRO_PLANTEL},
        {"rol": "ADMIN_SISTEMA", "institucion_id": None},
    ],
)
def test_los_datos_que_chocan_dan_409_y_no_cambian_nada(interno, cambio):
    interno.post(PERFILES, ALTA, format="json")
    antes = list(PerfilPersona.objects.values()), list(MembresiaInstitucion.objects.values())
    assert interno.post(PERFILES, {**ALTA, **cambio}, format="json").status_code == 409
    assert (list(PerfilPersona.objects.values()), list(MembresiaInstitucion.objects.values())) == antes


def test_repetir_el_alta_no_reactiva_a_un_administrador_dado_de_baja(interno):
    interno.post(PERFILES, ALTA, format="json")
    MembresiaInstitucion.objects.update(estado="INACTIVA")
    assert interno.post(PERFILES, ALTA, format="json").status_code == 409
    assert MembresiaInstitucion.objects.get().estado == "INACTIVA"


@pytest.mark.parametrize(
    "cambio",
    [
        {"institucion_id": None},
        {"rol": "ADMIN_SISTEMA"},
        {"rol": "PADRE"},
        {"rol": "GUARDIA"},
        {"rol": "CUIDADOR_FIJO"},
        {"cedula": "1234567890"},
        {"cedula": ""},
        {"nombres": ""},
        {"telefono": "1" * 16},
        {"usuario_id": 0},
        {"usuario_id": 2**63},
    ],
)
def test_datos_invalidos_dan_400(interno, cambio):
    assert interno.post(PERFILES, {**ALTA, **cambio}, format="json").status_code == 400
    assert filas() == (0, 0)


def test_si_falla_la_membresia_no_queda_el_perfil(interno, monkeypatch):
    def falla(**datos):
        raise IntegrityError

    monkeypatch.setattr(MembresiaInstitucion.objects, "create", falla)
    assert interno.post(PERFILES, ALTA, format="json").status_code == 409
    assert filas() == (0, 0)


# --- Deshacer ---


def test_deshacer_libera_la_cedula(interno):
    interno.post(PERFILES, ALTA, format="json")
    assert interno.delete(f"{PERFILES}12/").status_code == 204
    assert filas() == (0, 0)
    assert interno.delete(f"{PERFILES}12/").status_code == 404
    assert interno.post(PERFILES, {**ALTA, "usuario_id": 13}, format="json").status_code == 201


def test_deshacer_no_borra_a_un_padre(interno):
    crear_perfil(12)
    crear_membresia(12, "PADRE", estado="INACTIVA")
    assert interno.delete(f"{PERFILES}12/").status_code == 409
    assert filas() == (1, 1)


# --- Un rol por cuenta ---


@pytest.mark.parametrize("plantel, rol", [(PLANTEL, "PADRE"), (OTRO_PLANTEL, "CUIDADOR_FIJO")])
def test_una_cuenta_con_rol_activo_no_recibe_otro(admin, plantel, rol):
    crear_perfil(20)
    crear_membresia(20, rol, plantel)
    with pytest.raises(ConflictoMembresia) as error:
        alta_membresia(admin, usuario_id=20, rol="ADMIN_ESCOLAR")
    assert "plantel" not in str(error.value)
    inactiva = crear_membresia(20, "ADMIN_ESCOLAR", estado="INACTIVA")
    with pytest.raises(ConflictoMembresia):
        reactivar_membresia(admin, inactiva.pk)
    inactiva.refresh_from_db()
    assert inactiva.estado == "INACTIVA"


def test_tras_la_baja_puede_recibir_otro_rol(admin):
    crear_perfil(20)
    crear_membresia(20, "PADRE", OTRO_PLANTEL, estado="INACTIVA")
    assert alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO").estado == "ACTIVA"


# --- Padre titular (#28): lo consulta ms-cuidadores ---


def padre_interno(api, perfil_id, institucion_id=PLANTEL):
    return api.get(f"{BASE}padres/{perfil_id}/", {"institucion_id": institucion_id})


def test_un_padre_activo_del_plantel_entrega_solo_los_datos_del_pase(interno):
    perfil = crear_perfil(12, telefono="0991234567", foto_documento_key="documentos/12.bin")
    crear_membresia(12, "PADRE")
    respuesta = padre_interno(interno, perfil.pk)
    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "perfil_id": perfil.pk, "usuario_id": 12, "cedula": cedula(12), "nombres": "Ana", "apellidos": "Pérez",
    }


@pytest.mark.parametrize(
    "membresias",
    [
        [],
        [("PADRE", OTRO_PLANTEL, "ACTIVA")],
        [("PADRE", PLANTEL, "INACTIVA")],
        [("PADRE", PLANTEL, "INACTIVA"), ("PADRE", OTRO_PLANTEL, "ACTIVA")],
        [("GUARDIA", PLANTEL, "ACTIVA")],
        [("CUIDADOR_FIJO", PLANTEL, "ACTIVA")],
        [("ADMIN_ESCOLAR", PLANTEL, "ACTIVA")],
    ],
)
def test_quien_no_es_padre_activo_del_plantel_responde_igual_que_uno_inexistente(membresias, interno):
    perfil = crear_perfil(12)
    for rol, plantel, estado in membresias:
        jornada = {"puerta_id": 1, "hora_inicio": "07:00", "hora_fin": "13:00", "dias_semana": "1,2,3,4,5"}
        crear_membresia(12, rol, plantel, estado=estado, **(jornada if rol == "GUARDIA" else {}))
    respuesta = padre_interno(interno, perfil.pk)
    inexistente = padre_interno(interno, perfil.pk + 999)
    assert (respuesta.status_code, inexistente.status_code) == (404, 404)
    assert respuesta.json() == inexistente.json()
    assert cedula(12) not in respuesta.content.decode()


@pytest.mark.parametrize("consulta", [{}, {"institucion_id": ""}, {"institucion_id": "0"},
                                      {"institucion_id": "-1"}, {"institucion_id": "uno"},
                                      {"institucion_id": str(2**63)}])
def test_sin_plantel_valido_es_400(consulta, interno):
    perfil = crear_perfil(12)
    crear_membresia(12, "PADRE")
    respuesta = interno.get(f"{BASE}padres/{perfil.pk}/", consulta)
    assert respuesta.status_code == 400 and list(respuesta.json()) == ["institucion_id"]


@pytest.mark.parametrize("perfil_id", [0, 2**63 - 1, 2**63, 10**30])
def test_un_perfil_id_fuera_de_rango_es_404(perfil_id, interno):
    assert padre_interno(interno, perfil_id).status_code == 404


@pytest.mark.parametrize("token", [None, "", "otro-token"])
def test_los_datos_del_padre_exigen_el_token_de_servicio(token):
    perfil = crear_perfil(12)
    crear_membresia(12, "PADRE")
    api = APIClient()
    if token is not None:
        api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token)
    respuesta = padre_interno(api, perfil.pk)
    assert respuesta.status_code == 401 and cedula(12) not in respuesta.content.decode()


def test_el_jwt_de_una_persona_no_entrega_los_datos_del_padre(admin):
    perfil = crear_perfil(12)
    crear_membresia(12, "PADRE")
    assert padre_interno(cliente_jwt(), perfil.pk).status_code == 401
