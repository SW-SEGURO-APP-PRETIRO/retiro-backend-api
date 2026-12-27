"""Cuenta del cuidador fijo aprobado (BE-2.4): `POST /api/v1/identidades/cuidadores-fijos/`."""
import pytest

from identidades.errores import ServicioNoDisponible
from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import ConflictoMembresia
from tests.conftest import CUENTA, PLANTEL, cedula
from tests.test_altas import CORREO, nada_guardado, persona
from tests.test_api import cliente, redis_falso

__all__ = ["redis_falso"]

pytestmark = pytest.mark.django_db

FIJOS = "/api/v1/identidades/cuidadores-fijos/"


def pedir(api=None, correo=CORREO, **datos):
    return (api or cliente()).post(FIJOS, {"correo": correo, **persona(), **datos}, format="json")


def test_crea_la_cuenta_del_fijo_sin_foto_ni_jornada(admin, auth, fotos):
    respuesta = pedir()
    assert respuesta.status_code == 201, respuesta.json()
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    perfil = PerfilPersona.objects.get(usuario_id=CUENTA)
    cuerpo = respuesta.json()
    assert (cuerpo["rol"], cuerpo["institucion_id"], cuerpo["perfil_id"]) == ("CUIDADOR_FIJO", PLANTEL, perfil.pk)
    assert type(cuerpo["perfil_id"]) is int
    assert (membresia.puerta_id, membresia.hora_inicio, membresia.hora_fin, membresia.dias_semana) == (
        None, None, None, "",
    )
    assert perfil.foto_documento_key == ""
    assert [paso for paso, _ in auth.llamadas] == ["crear", "activar"]
    assert fotos.objetos == {}


def test_no_necesita_minio_ni_fernet(admin, auth, settings, monkeypatch):
    from identidades import almacen

    settings.FERNET_KEY = ""
    monkeypatch.setattr(almacen, "almacen", lambda: pytest.fail("no usa el almacén de fotos"))
    assert pedir().status_code == 201


def test_repetir_igual_devuelve_el_mismo_perfil(admin, auth):
    primera, segunda = pedir(), pedir()
    assert (primera.status_code, segunda.status_code) == (201, 200)
    assert primera.json()["perfil_id"] == segunda.json()["perfil_id"]
    assert [paso for paso, _ in auth.llamadas].count("activar") == 2
    assert PerfilPersona.objects.filter(cedula=persona()["cedula"]).count() == 1


def test_otro_correo_con_la_misma_cedula_es_conflicto(admin, auth):
    assert pedir().status_code == 201
    auth.usuario_id = CUENTA + 1  # otro correo es otra cuenta en ms-auth
    assert pedir(correo="otro@example.com").status_code == 409
    assert not PerfilPersona.objects.filter(usuario_id=CUENTA + 1).exists()


def test_el_correo_de_otra_cuenta_es_conflicto(admin, auth):
    # ms-auth responde 409 a un correo que ya tiene cuenta activa.
    auth.fallos["crear"] = ConflictoMembresia("El correo ya está registrado.")
    assert pedir().status_code == 409
    nada_guardado()


def test_sin_clave_enviada_responde_503_y_repetir_la_envia(admin, auth):
    auth.fallos["activar"] = ServicioNoDisponible()
    assert pedir().status_code == 503
    del auth.fallos["activar"]
    assert pedir().status_code == 200


@pytest.mark.parametrize(
    "claims",
    [
        {"step_up": False},
        {"rol": "PADRE"},
        {"rol": "GUARDIA"},
        {"rol": "CUIDADOR_FIJO"},
        {"rol": "ADMIN_SISTEMA", "institucion_id": None},
    ],
)
def test_sin_permiso_responde_403_y_no_llama_a_ms_auth(admin, auth, claims):
    assert pedir(cliente(**claims)).status_code == 403
    assert auth.llamadas == []
    nada_guardado()


def test_cedula_invalida_responde_400_sin_crear_la_cuenta(admin, auth):
    assert pedir(cedula=cedula(30)[:-1]).status_code == 400
    assert auth.llamadas == []


def test_publica_membresia_creada(admin, auth, eventos, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        assert pedir().status_code == 201
    [evento] = eventos
    assert evento["tipo"] == "membresia.creada"
    assert evento["detalle"]["rol"] == "CUIDADOR_FIJO"
    assert evento["institucion_id"] == PLANTEL
