"""Rutas `/internos/`: caso 26 de notes/seguridad/ataques-qr-y-auth.md y altas de cuentas."""
import json
import re
from types import SimpleNamespace

import jwt
import pytest
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core import mail
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from cuentas import correo, instituciones, internos
from cuentas.errores import Conflicto, ServicioNoDisponible
from cuentas.identidades import IdentidadesHttp
from cuentas.models import Usuario
from tests.conftest import CLAVE, CORREO

BASE = "/api/v1/auth/internos/"
pytestmark = pytest.mark.django_db


@pytest.fixture
def interno():
    def _interno(ruta, cuerpo=None, token=settings.INTERNAL_SERVICE_TOKEN):
        cabecera = {} if token is None else {"HTTP_X_INTERNAL_SERVICE_TOKEN": token}
        return APIClient().post(f"{BASE}{ruta}/", cuerpo or {}, format="json", **cabecera)

    return _interno


def postulante(institucion=7, email=CORREO, **cambios):
    return {
        "institucion_id": institucion, "correo": email, "cedula": "1710034065", "nombres": "Rosa",
        "apellidos": "Mena", "telefono": "", "password_hash": make_password(CLAVE), "contrasena_temporal": False,
        **cambios,
    }


def accion(institucion=7, usuario=None, **extra):
    return {"institucion_id": institucion, "usuario_id": usuario, **extra}


@pytest.mark.parametrize("token", [None, "", "otro", "ñ"])
@pytest.mark.parametrize("ruta", ["postulantes", "postulantes/7/activar", "cuentas", "cuentas/1/activar"])
def test_sin_el_token_interno_nadie_entra(token, ruta, interno):
    assert interno(ruta, postulante(), token).status_code == 403
    assert not Usuario.objects.exists()


def test_con_el_token_sin_configurar_no_entra_nadie(interno, settings):
    settings.INTERNAL_SERVICE_TOKEN = ""
    assert interno("cuentas", {"correo": CORREO}, token="").status_code == 403


@pytest.mark.parametrize("telefono, guardado", [("+593 99 123-4567", "+593991234567"), ("", "")])
def test_el_telefono_se_envia_sin_separadores(telefono, guardado, interno, fuente, monkeypatch):
    recibido = {}
    monkeypatch.setattr(fuente, "crear_perfil", lambda **d: recibido.update(d["persona"]))
    assert interno("postulantes", postulante(telefono=telefono)).status_code == 201
    assert recibido["telefono"] == guardado


def test_el_postulante_entra_solo_cuando_aprueban_su_plantel(interno, ingresar, fuente):
    creado = interno("postulantes", postulante())
    assert creado.status_code == 201, creado.json()
    pk = creado.json()["usuario_id"]
    assert fuente.perfiles == {pk: (7, "ADMIN_ESCOLAR", "1710034065")}
    assert ingresar().status_code == 401
    # Esta ruta no sirve para saltarse la aprobación.
    assert interno(f"cuentas/{pk}/activar").status_code == 409
    assert interno("postulantes/8/activar", accion(8, pk)).status_code == 404
    assert interno("postulantes/7/activar", accion(8, pk)).status_code == 400
    assert interno("postulantes/7/activar", accion(7, pk + 1)).status_code == 409
    assert ingresar().status_code == 401
    for _ in range(2):
        assert interno("postulantes/7/activar", accion(7, pk)).status_code == 200
    assert ingresar().json()["datos"]["requiere_cambio_contrasena"] is False
    assert interno("postulantes/7/compensar", accion(7, pk)).status_code == 409
    assert interno("postulantes/7/desactivar", accion(7, pk)).status_code == 200
    assert ingresar().status_code == 401


def test_compensar_no_borra_la_cuenta_de_otra_persona(interno, fuente):
    ajena = interno("postulantes", postulante(7)).json()["usuario_id"]
    assert interno("postulantes", postulante(8)).status_code == 409
    # `ms-instituciones` compensa con el correo que chocó.
    assert interno("postulantes/8/compensar", accion(8, correo=CORREO)).status_code == 200
    assert Usuario.objects.filter(pk=ajena).exists()
    for _ in range(2):
        assert interno("postulantes/7/compensar", accion(7, correo=CORREO)).status_code == 200
    assert not Usuario.objects.exists() and fuente.perfiles == {}


@pytest.mark.parametrize("cambios", [
    {"password_hash": CLAVE},
    {"password_hash": "argon2$argon2id$v=19$m=1024,t=1,p=1$c2FsdA$aGFzaA"},
    {"contrasena_temporal": True},
    {"telefono": "1234567890123456"},
    {"estado_cuenta": "ACTIVA"},
])
def test_rechaza_un_postulante_mal_formado(cambios, interno):
    assert interno("postulantes", postulante(**cambios)).status_code == 400
    assert not Usuario.objects.exists()


def test_si_identidades_falla_no_queda_la_cuenta(interno, fuente, monkeypatch):
    def caido(**datos):
        raise ServicioNoDisponible

    monkeypatch.setattr(fuente, "crear_perfil", caido)
    assert interno("postulantes", postulante()).status_code == 503
    assert not Usuario.objects.exists()


def clave_enviada() -> str:
    return re.search(r"Clave temporal: (\S+)", mail.outbox[-1].body)[1]


def test_la_clave_temporal_sale_solo_por_correo(interno, ingresar, reloj):
    pk = interno("cuentas", {"correo": CORREO}).json()["usuario_id"]
    assert interno("cuentas", {"correo": CORREO.upper()}).json()["usuario_id"] == pk
    assert mail.outbox == []
    activada = interno(f"cuentas/{pk}/activar")
    assert (activada.status_code, activada.json()) == (200, {})
    assert interno(f"cuentas/{pk}/activar").status_code == 200
    assert [m.to for m in mail.outbox] == [[CORREO]]
    clave = clave_enviada()
    assert len(clave) == 16 and clave not in Usuario.objects.get().password_hash
    assert ingresar(clave=clave).json()["datos"]["requiere_cambio_contrasena"] is True
    # Ya activa, otra alta con el mismo correo es un conflicto y no la toca.
    assert interno("cuentas", {"correo": CORREO}).status_code == 409
    reloj.avanzar(72 * 3600)
    assert ingresar(clave=clave).status_code == 401
    assert interno(f"cuentas/{pk}/activar").status_code == 200
    assert clave_enviada() != clave and ingresar(clave=clave_enviada()).status_code == 200


# --- El 409 dice qué cuenta usa ese correo, solo a otro servicio (#27) ---


@pytest.mark.parametrize("estado", ["ACTIVA", "BLOQUEADA"])
def test_repetir_un_alta_ya_activada_devuelve_el_id_en_el_conflicto(estado, cuenta, interno, caplog):
    usuario, _ = cuenta(estado=estado)
    antes = Usuario.objects.values().get()
    respuesta = interno("cuentas", {"correo": CORREO.upper()})
    assert respuesta.status_code == 409
    error = respuesta.json()["error"]
    assert (error["codigo"], error["detalles"]) == ("CONFLICTO", {"usuario_id": usuario.pk})
    assert Usuario.objects.values().get() == antes and mail.outbox == []
    assert CORREO not in respuesta.content.decode().lower() and CORREO not in caplog.text.lower()


def test_el_conflicto_no_senala_a_un_administrador_del_sistema(cuenta, interno):
    usuario, _ = cuenta()
    Usuario.objects.filter(pk=usuario.pk).update(es_admin_sistema=True)
    respuesta = interno("cuentas", {"correo": CORREO})
    assert respuesta.status_code == 409 and respuesta.json()["error"]["detalles"] == {}


def test_sin_el_token_interno_no_se_sabe_de_quien_es_el_correo(cuenta, interno):
    cuenta()
    for token in (None, "otro"):
        respuesta = interno("cuentas", {"correo": CORREO}, token=token)
        assert respuesta.status_code == 403 and "usuario_id" not in respuesta.content.decode()


def test_el_conflicto_de_un_postulante_no_lleva_el_id(cuenta, interno):
    cuenta()
    respuesta = interno("postulantes", postulante())
    assert respuesta.status_code == 409 and respuesta.json()["error"]["detalles"] == {}


def test_activar_no_toca_una_cuenta_en_uso_ni_una_bloqueada(cuenta, interno, ingresar):
    usuario, codigo = cuenta()
    bloqueada, _ = cuenta(email="bloqueada@example.com", estado="BLOQUEADA")
    assert interno(f"cuentas/{usuario.pk}/activar").status_code == 200
    assert interno(f"cuentas/{bloqueada.pk}/activar").status_code == 409
    assert interno("cuentas/999/activar").status_code == 404
    assert mail.outbox == [] and ingresar(codigo()).status_code == 200


def test_si_el_correo_falla_la_cuenta_no_se_activa(interno, monkeypatch, caplog):
    pk = interno("cuentas", {"correo": CORREO}).json()["usuario_id"]
    claves = []

    def caido(*, message, **resto):
        claves.append(re.search(r"Clave temporal: (\S+)", message)[1])
        raise OSError(message)

    monkeypatch.setattr(correo, "send_mail", caido)
    assert interno(f"cuentas/{pk}/activar").status_code == 503
    assert Usuario.objects.get().estado_cuenta == "PENDIENTE"
    assert claves[0] not in caplog.text


# --- Administrador del sistema ---

ADMIN = {"correo": "admin@example.com", "cedula": "1710034065", "nombres": "Ana", "apellidos": "Paz"}


def test_el_comando_crea_un_administrador_del_sistema(ingresar, fuente, capsys):
    call_command("crear_admin_sistema", **ADMIN)
    usuario = Usuario.objects.get()
    assert usuario.es_admin_sistema and fuente.perfiles == {usuario.pk: (None, "ADMIN_SISTEMA", "1710034065")}
    assert clave_enviada() not in capsys.readouterr().out
    datos = ingresar(clave=clave_enviada(), correo=ADMIN["correo"]).json()["datos"]
    assert datos["requiere_cambio_contrasena"] and datos["requiere_enrolamiento"]


def test_el_comando_no_asciende_una_cuenta_que_ya_existe(interno):
    interno("cuentas", {"correo": ADMIN["correo"]})
    with pytest.raises(CommandError):
        call_command("crear_admin_sistema", **ADMIN)
    assert not Usuario.objects.get().es_admin_sistema and mail.outbox == []


def test_ninguna_ruta_crea_un_administrador_del_sistema(interno):
    assert interno("cuentas", {"correo": CORREO, "es_admin_sistema": True}).status_code == 400
    assert interno("postulantes", postulante(es_admin_sistema=True)).status_code == 400
    assert not Usuario.objects.exists()


def test_el_administrador_del_sistema_recibe_un_token_sin_plantel(cuenta, ingresar):
    usuario, codigo = cuenta()
    Usuario.objects.filter(pk=usuario.pk).update(es_admin_sistema=True)
    access = ingresar(codigo()).json()["datos"]["access"]
    claims = jwt.decode(access, options={"verify_signature": False})
    assert (claims["rol"], claims["institucion_id"]) == ("ADMIN_SISTEMA", None)


# --- Cliente de ms-identidades ---


@pytest.fixture
def remoto(monkeypatch):
    llamadas = []

    def preparar(estado, datos=None):
        def pedir(metodo, url, headers, body):
            llamadas.append((metodo, url, headers["X-Internal-Service-Token"], body and json.loads(body)))
            return SimpleNamespace(status=estado, data=json.dumps(datos).encode() if datos is not None else b"")

        monkeypatch.setattr(internos, "_http", SimpleNamespace(request=pedir))
        return IdentidadesHttp("http://ids"), llamadas

    return preparar


def test_contexto_exige_una_sola_membresia(remoto):
    una = {"rol": "PADRE", "institucion_id": 7}
    cliente, llamadas = remoto(200, {"perfil_id": 45, "membresias": [una]})
    contexto = cliente.contexto(3, es_admin_sistema=False)
    assert (contexto.perfil_id, contexto.rol, contexto.institucion_id) == (45, "PADRE", 7)
    assert llamadas == [("GET", "http://ids/api/v1/identidades/internos/usuarios/3/contexto/", settings.INTERNAL_SERVICE_TOKEN, None)]
    assert remoto(200, {"perfil_id": 45, "membresias": []})[0].contexto(3, es_admin_sistema=False) is None
    assert remoto(200, {"perfil_id": 45, "membresias": [una, una]})[0].contexto(3, es_admin_sistema=False) is None
    assert remoto(404)[0].contexto(3, es_admin_sistema=False) is None


@pytest.mark.parametrize("membresias", [[], [{"rol": "PADRE", "institucion_id": 7}]])
def test_nadie_deja_fuera_al_administrador_del_sistema_agregandole_una_membresia(membresias, remoto):
    contexto = remoto(200, {"perfil_id": 45, "membresias": membresias})[0].contexto(3, es_admin_sistema=True)
    assert (contexto.perfil_id, contexto.rol, contexto.institucion_id) == (45, "ADMIN_SISTEMA", None)


@pytest.mark.parametrize("estado, datos", [(500, None), (403, None), (200, {}), (200, []),
    (200, {"perfil_id": 1, "membresias": [{"rol": "ADMIN_SISTEMA", "institucion_id": 7}]}),
    (200, {"perfil_id": 1, "membresias": [{"rol": "PADRE", "institucion_id": None}]}),
    (200, {"perfil_id": 1, "membresias": [{"rol": "PADRE", "institucion_id": 0}]}),
    (200, {"perfil_id": None, "membresias": [{"rol": "PADRE", "institucion_id": 7}]}),
    (200, {"perfil_id": True, "membresias": [{"rol": "PADRE", "institucion_id": 7}]}),
    (200, {"perfil_id": -1, "membresias": [{"rol": "PADRE", "institucion_id": 7}]}),
])
def test_una_respuesta_inesperada_falla_cerrado(estado, datos, remoto):
    with pytest.raises(ServicioNoDisponible):
        remoto(estado, datos)[0].contexto(3, es_admin_sistema=False)


def test_crear_y_eliminar_perfil(remoto):
    datos = {"usuario_id": 3, "institucion_id": 7, "rol": "ADMIN_ESCOLAR", "persona": {"cedula": "1710034065"}}
    remoto(201, {"perfil_id": 45})[0].crear_perfil(**datos)
    with pytest.raises(Conflicto):
        remoto(409)[0].crear_perfil(**datos)
    with pytest.raises(ServicioNoDisponible):
        remoto(404)[0].crear_perfil(**datos)
    remoto(404)[0].eliminar_perfil(3)


# `conftest` reemplaza `instituciones.nombre`; esta es la original.
nombre_real = instituciones.nombre


def test_nombre_del_plantel(remoto, settings):
    settings.MS_INSTITUCIONES_URL = "http://inst"
    _, llamadas = remoto(200, {"nombre": "Colegio Montebello"})
    assert nombre_real(7) == "Colegio Montebello"
    assert llamadas[0][:2] == ("GET", "http://inst/api/v1/instituciones/internos/7/nombre/")


@pytest.mark.parametrize("estado, datos", [(404, None), (401, None), (200, {}), (200, []), (200, {"nombre": " "})])
def test_sin_el_nombre_del_plantel_falla_cerrado(estado, datos, remoto, settings):
    settings.MS_INSTITUCIONES_URL = "http://inst"
    remoto(estado, datos)
    with pytest.raises(ServicioNoDisponible):
        nombre_real(7)


def test_sin_direccion_configurada_falla_cerrado(settings):
    settings.MS_INSTITUCIONES_URL = ""
    with pytest.raises(ServicioNoDisponible):
        nombre_real(7)
