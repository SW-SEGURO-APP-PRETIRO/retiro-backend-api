"""BE-1.7 (#18): criterios de `ms-auth` que se comprueban sobre todas sus rutas a la vez.

El formato de cada respuesta lo compara con el contrato el fixture `respuestas_segun_el_contrato`,
en esta y en las demás pruebas. Aquí están las rutas, los cuerpos y los criterios de punta a punta.
"""
import re

import pyotp
import pytest
from django.urls import get_resolver

from cuentas.models import Usuario
from tests import contrato
from tests.conftest import CLAVE, CORREO, NUEVA, RUTA
from tests.test_administracion import accion, administrador  # noqa: F401
from tests.test_sesiones import abrir, cola, leer, reautenticar  # noqa: F401

AJENOS = {"institucion_id": 9999, "rol": "ADMIN_SISTEMA", "usuario_id": 8888}
CON_CUERPO = [ruta for ruta, metodos in contrato.CONTRATO["paths"].items() if "post" in metodos]
TEXTO = "x" * 12
EJEMPLOS = {"correo": CORREO, "codigo_totp": "123456"}


def publicas() -> dict[str, object]:
    """Rutas del código con la misma escritura que el contrato."""
    rutas = {}
    for patron in get_resolver().url_patterns:
        ruta = "/" + re.sub(r"<int:(\w+)>", r"{\1}", str(patron.pattern))
        if ruta.startswith(RUTA) and not ruta.startswith(f"{RUTA}internos/"):
            rutas[ruta] = patron.callback.view_class
    return rutas


def cuerpo_valido(ruta: str) -> dict:
    esquema = contrato.esquema_del_cuerpo(contrato.CONTRATO["paths"][ruta]["post"])
    return {campo: EJEMPLOS.get(campo, TEXTO) for campo in esquema.get("properties", {})}


# --- El contrato publicado es el del código ---


def test_el_contrato_tiene_las_mismas_rutas_y_metodos_que_el_codigo():
    codigo = {ruta: {m for m in ("get", "post", "put", "patch", "delete") if hasattr(v, m)} for ruta, v in publicas().items()}
    assert codigo == {ruta: set(metodos) for ruta, metodos in contrato.CONTRATO["paths"].items()}


@pytest.mark.parametrize("ruta", [r for r in CON_CUERPO if "{" not in r])
def test_el_cuerpo_del_contrato_es_el_que_lee_el_codigo(ruta):
    esquema = contrato.esquema_del_cuerpo(contrato.CONTRATO["paths"][ruta]["post"])
    campos = publicas()[ruta].serializer().fields
    assert esquema["additionalProperties"] is False
    assert set(esquema["properties"]) == set(campos)
    assert set(esquema["required"]) == {nombre for nombre, campo in campos.items() if campo.required}


# --- El cuerpo no decide quién es la persona ni de qué plantel ---


@pytest.mark.parametrize("campo", AJENOS)
@pytest.mark.parametrize("ruta", CON_CUERPO)
def test_institucion_rol_y_usuario_del_cuerpo_no_se_aceptan(ruta, campo, administrador, enviar, cola):  # noqa: F811
    if ruta.endswith("/sustituir/") and campo == "institucion_id":
        pytest.skip("El ADMIN_SISTEMA no tiene plantel y debe decir cuál: lo cubre test_sustitucion.py.")
    _, _, delicado = administrador()
    antes = list(Usuario.objects.values())
    nombre = ruta.removeprefix(RUTA).strip("/").replace("{usuario_id}", str(antes[0]["id"]))
    respuesta = enviar(nombre, access=delicado, **cuerpo_valido(ruta), **{campo: AJENOS[campo]})
    assert respuesta.status_code in (400, 401), respuesta.json()
    assert list(Usuario.objects.values()) == antes and cola == []


def test_los_claims_salen_de_la_cuenta_y_no_del_cuerpo(abrir, enviar):  # noqa: F811
    usuario, codigo, tokens = abrir()
    delicado = reautenticar(enviar, tokens, codigo()).json()["datos"]["access"]
    renovado = enviar("refresh", refresh=tokens["refresh"]).json()["datos"]["access"]
    for token in (tokens["access"], tokens["refresh"], renovado, delicado):
        claims = leer(token)
        assert (claims["sub"], claims["rol"], claims["institucion_id"]) == (str(usuario.pk), "PADRE", 7)


# --- Una cuenta PENDIENTE no obtiene JWT ---


@pytest.mark.parametrize("enrolada", [True, False])
def test_una_cuenta_pendiente_no_obtiene_jwt_por_ninguna_ruta(enrolada, abrir, cuenta, ingresar, enviar):  # noqa: F811
    otra, codigo_otra = cuenta(email="otra@example.com", estado="PENDIENTE", enrolada=enrolada)
    usuario, codigo, tokens = abrir()
    Usuario.objects.filter(pk=usuario.pk).update(estado_cuenta="PENDIENTE")
    respuestas = [
        ingresar(correo=otra.correo),
        ingresar(codigo_otra(), correo=otra.correo),
        ingresar(codigo()),
        enviar("refresh", refresh=tokens["refresh"]),
        reautenticar(enviar, tokens, codigo()),
    ]
    for respuesta in respuestas:
        assert respuesta.status_code == 401 and set(respuesta.json()) == {"error"}


# --- El secreto TOTP se muestra una sola vez ---


def test_el_secreto_totp_sale_en_una_sola_respuesta(cuenta, ingresar, enviar, reloj):
    usuario, _ = cuenta(enrolada=False, temporal=True)
    ticket = ingresar().json()["datos"]["ticket"]
    cambio = {"ticket": ticket, "contrasena_actual": CLAVE, "nueva_contrasena": NUEVA}
    mostrado = enviar("cambiar-contrasena-temporal", **cambio)
    datos = mostrado.json()["datos"]
    secreto = datos["secreto_totp"]
    assert mostrado["Cache-Control"] == "no-store"

    def codigo():
        return pyotp.TOTP(secreto).generate_otp(int(reloj.ahora) // 30)

    posteriores = [
        enviar("cambiar-contrasena-temporal", **cambio),
        enviar("enrolar-totp", ticket=ticket),
        enviar("confirmar-enrolamiento", ticket=datos["ticket_confirmacion"], codigo_totp=codigo()),
    ]
    reloj.avanzar(30)
    ingreso = ingresar(codigo(), clave=NUEVA)
    tokens = ingreso.json()["datos"]
    reloj.avanzar(30)
    posteriores += [
        ingreso,
        enviar("refresh", refresh=tokens["refresh"]),
        enviar("reautenticar", access=tokens["access"], contrasena=NUEVA, codigo_totp=codigo()),
    ]
    assert [r.status_code for r in posteriores] == [400, 400, 200, 200, 200, 200]
    assert all(secreto not in r.content.decode() for r in posteriores)
    usuario.refresh_from_db()
    assert usuario.totp_activo and secreto not in usuario.totp_secreto_cifrado
