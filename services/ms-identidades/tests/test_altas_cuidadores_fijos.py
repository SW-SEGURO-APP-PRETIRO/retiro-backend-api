"""Cuenta del cuidador fijo aprobado (BE-2.4): `POST /api/v1/identidades/cuidadores-fijos/`."""
import json
from pathlib import Path

import pytest
import yaml

from identidades import cuentas_auth
from identidades.errores import ServicioNoDisponible
from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import ConflictoMembresia
from tests.conftest import CUENTA, OTRO_PLANTEL, PLANTEL, cedula, crear_membresia, crear_perfil
from tests.test_altas import CORREO, formulario, guardia, http, nada_guardado, persona, servidor
from tests.test_api import cliente, redis_falso

__all__ = ["redis_falso", "servidor"]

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


# --- El 409 de ms-auth con la cuenta que usa el correo (#105) ---


def cuerpo_409(detalles):
    error = {"codigo": "CONFLICTO", "mensaje": "El correo ya tiene una cuenta.", "detalles": detalles}
    return json.dumps({"error": error}).encode()


def test_el_409_de_crear_trae_la_cuenta(servidor):
    servidor.respuesta = (409, cuerpo_409({"usuario_id": 123}))
    with pytest.raises(cuentas_auth.CorreoConCuenta) as error:
        http(servidor.url).crear(CORREO)
    assert error.value.usuario_id == 123


@pytest.mark.parametrize(
    "cuerpo",
    [
        cuerpo_409({}), cuerpo_409(None), cuerpo_409([123]), b"{}", b"[]", b'"error"', b'{"error": "CONFLICTO"}',
        b"<html>", b"", b"\xff",
        *[cuerpo_409({"usuario_id": valor}) for valor in ("7", True, False, 0, -1, 7.0, None, [7])],
    ],
)
def test_sin_una_cuenta_valida_en_el_409_no_hay_usuario_id(servidor, cuerpo):
    servidor.respuesta = (409, cuerpo)
    with pytest.raises(cuentas_auth.CorreoConCuenta) as error:
        http(servidor.url).crear(CORREO)
    assert error.value.usuario_id is None


def test_el_409_de_activar_sigue_siendo_un_conflicto_normal(servidor):
    servidor.respuesta = (409, cuerpo_409({"usuario_id": 123}))
    with pytest.raises(ConflictoMembresia) as error:
        http(servidor.url).activar(7)
    assert not isinstance(error.value, cuentas_auth.CorreoConCuenta)


# --- Repetir el alta con la cuenta ya activa ---


def ya_activa(auth, usuario_id=CUENTA):
    """Desde ahora ms-auth responde que el correo es de una cuenta que ya no está PENDIENTE."""
    auth.fallos["crear"] = cuentas_auth.CorreoConCuenta("El correo ya tiene una cuenta. Use otro correo.", usuario_id)
    auth.llamadas.clear()


def filas():
    return (
        list(PerfilPersona.objects.order_by("pk").values()),
        list(MembresiaInstitucion.objects.order_by("pk").values()),
    )


def test_con_la_cuenta_activa_devuelve_el_mismo_perfil_sin_otra_clave(
    admin, auth, eventos, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        primera = pedir()
    ya_activa(auth)
    eventos.clear()
    antes = filas()
    with django_capture_on_commit_callbacks(execute=True) as pendientes:
        segunda = pedir()
    assert (primera.status_code, segunda.status_code) == (201, 200), segunda.json()
    assert segunda.json()["perfil_id"] == primera.json()["perfil_id"]
    assert segunda.json()["id"] == primera.json()["id"]
    assert (primera.json()["clave_temporal"], segunda.json()["clave_temporal"]) == ("ENVIADA", "CUENTA_ACTIVA")
    assert [paso for paso, _ in auth.llamadas] == ["crear"]
    assert (eventos, pendientes, filas()) == ([], [], antes)


@pytest.mark.parametrize("usuario_id", [None, CUENTA + 1], ids=["sin_usuario_id", "cuenta_sin_perfil"])
def test_sin_cuenta_comprobable_sigue_el_409(admin, auth, usuario_id):
    assert pedir().status_code == 201
    ya_activa(auth, usuario_id)
    antes = filas()
    respuesta = pedir()
    assert respuesta.status_code == 409
    assert respuesta.json() == {"detalle": "El correo ya tiene una cuenta. Use otro correo."}
    assert [paso for paso, _ in auth.llamadas] == ["crear"]
    assert filas() == antes


def test_el_correo_de_una_cuenta_con_otra_cedula_es_409(admin, auth):
    crear_perfil(30)
    crear_membresia(30, "CUIDADOR_FIJO")
    ya_activa(auth, 30)
    antes = filas()
    assert pedir().status_code == 409
    assert filas() == antes


@pytest.mark.parametrize("campo", ["nombres", "apellidos", "telefono"])
def test_con_otros_datos_es_409(admin, auth, campo):
    assert pedir().status_code == 201
    ya_activa(auth)
    antes = filas()
    assert pedir(**{campo: "0990000000" if campo == "telefono" else "Otro"}).status_code == 409
    assert filas() == antes


@pytest.mark.parametrize(
    "cambio",
    [{"institucion_id": OTRO_PLANTEL}, {"estado": "INACTIVA"}, {"rol": "PADRE"}],
    ids=["otro_plantel", "inactiva", "otro_rol"],
)
@pytest.mark.parametrize("momento", ["antes", "durante"])
def test_sin_la_membresia_de_fijo_activa_en_el_plantel_es_409(admin, auth, monkeypatch, cambio, momento):
    """`antes`: lo corta la validación. `durante`: cambió entre la validación y el 409 de ms-auth."""
    assert pedir().status_code == 201
    ya_activa(auth)

    def cambiar():
        MembresiaInstitucion.objects.filter(usuario_id=CUENTA).update(**cambio)

    if momento == "antes":
        cambiar()
    else:
        crear = auth.crear

        def crear_tras_el_cambio(correo):
            cambiar()
            return crear(correo)

        monkeypatch.setattr(auth, "crear", crear_tras_el_cambio)
    respuesta = pedir()
    assert respuesta.status_code == 409, respuesta.json()
    assert "perfil_id" not in respuesta.json()


@pytest.mark.parametrize("ruta", ["padres", "guardias", "administradores"])
def test_los_demas_roles_siguen_en_409(admin, auth, fotos, ruta):
    def alta():
        if ruta == "padres":
            return cliente().post(f"/api/v1/identidades/{ruta}/", formulario(), format="multipart")
        datos = guardia() if ruta == "guardias" else persona()
        return cliente().post(f"/api/v1/identidades/{ruta}/", datos, format="json")

    assert alta().status_code == 201
    ya_activa(auth)
    antes = filas()
    respuesta = alta()
    assert respuesta.status_code == 409
    assert respuesta.json() == {"detalle": "El correo ya tiene una cuenta. Use otro correo."}
    assert filas() == antes


def test_el_contrato_publica_cuenta_activa():
    ruta = Path(__file__).resolve().parents[3] / "contracts" / "openapi-ms-identidades.yaml"
    esquemas = yaml.safe_load(ruta.read_text(encoding="utf-8"))["components"]["schemas"]
    referencia = esquemas["AltaConCuenta"]["properties"]["clave_temporal"]
    enum = referencia.get("allOf", [referencia])[0].get("$ref", "").rsplit("/", 1)[-1]
    valores = esquemas[enum]["enum"] if enum else referencia["enum"]
    assert valores == ["ENVIADA", "CUENTA_ACTIVA"]
