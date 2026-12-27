"""Fallos encontrados en la revisión de seguridad (#85) y JWT falsificados (#18)."""
import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.contrib.auth.hashers import make_password
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient

from cuentas import services
from cuentas.models import Usuario
from shared import jwt_auth
from shared.drf_jwt import BearerJWTAuthentication
from tests.conftest import CLAVE, CORREO, NUEVA, RUTA
from tests.test_enrolamiento_y_recuperacion import codigo_de, confirmar, error, pedir

# --- Recuperar la clave no quita el bloqueo ---


def test_recuperar_no_quita_el_bloqueo_por_fallos(cuenta, ingresar, enviar, reloj):
    usuario, codigo = cuenta()
    malo = next(c for c in ("000000", "111111", "222222", "333333") if c not in map(codigo, (-1, 0, 1)))
    for _ in range(3):
        ingresar(malo)
    assert confirmar(enviar, pedir(enviar)).status_code == 200
    assert ingresar(codigo(), clave=NUEVA).status_code == 401
    reloj.avanzar(15 * 60)
    assert ingresar(codigo(), clave=NUEVA).status_code == 200


def test_recuperar_no_reinicia_el_contador(cuenta, ingresar, enviar):
    usuario, codigo = cuenta()
    for _ in range(2):
        ingresar(codigo(), clave="incorrecta")
    assert confirmar(enviar, pedir(enviar)).status_code == 200
    ingresar(codigo(), clave="incorrecta")
    usuario.refresh_from_db()
    assert usuario.bloqueado_hasta


# --- Un ticket no sobrevive al cambio de clave ---


def test_recuperar_anula_el_ticket_de_enrolamiento(cuenta, ingresar, enviar, reloj):
    usuario, _ = cuenta(enrolada=False)
    robado = ingresar().json()["datos"]["ticket"]
    assert confirmar(enviar, pedir(enviar)).status_code == 200
    assert error(enviar("enrolar-totp", ticket=robado)) == "TICKET_INVALIDO"
    # La dueña sí puede enrolar con su clave nueva.
    propio = ingresar(clave=NUEVA).json()["datos"]["ticket"]
    datos = enviar("enrolar-totp", ticket=propio).json()["datos"]
    codigo = codigo_de(datos["secreto_totp"], reloj)
    assert enviar("confirmar-enrolamiento", ticket=datos["ticket_confirmacion"], codigo_totp=codigo).status_code == 200


def test_recuperar_anula_el_ticket_de_confirmacion(cuenta, ingresar, enviar, reloj):
    usuario, _ = cuenta(enrolada=False)
    robado = enviar("enrolar-totp", ticket=ingresar().json()["datos"]["ticket"]).json()["datos"]
    assert confirmar(enviar, pedir(enviar)).status_code == 200
    codigo = codigo_de(robado["secreto_totp"], reloj)
    respuesta = enviar("confirmar-enrolamiento", ticket=robado["ticket_confirmacion"], codigo_totp=codigo)
    assert error(respuesta) == "TICKET_INVALIDO"
    usuario.refresh_from_db()
    assert not usuario.totp_activo


# --- El tiempo no delata si la cuenta existe ---


@pytest.mark.parametrize("correo", [CORREO, "nadie@example.com"])
def test_el_hash_se_calcula_antes_de_bloquear_la_fila(correo, cuenta, ingresar, monkeypatch):
    _, codigo = cuenta()
    pasos = []
    comprobar, atomica = services.check_password, services.transaction.atomic
    monkeypatch.setattr(services, "check_password", lambda *a: pasos.append("hash") or comprobar(*a))
    monkeypatch.setattr(services.transaction, "atomic", lambda *a, **o: pasos.append("fila") or atomica(*a, **o))
    assert ingresar(codigo(), clave="incorrecta", correo=correo).status_code == 401
    assert pasos[:2] == ["hash", "fila"] and pasos.count("hash") == 1


@pytest.mark.parametrize(("clave", "esperado"), [(CLAVE, 401), (NUEVA, 200)])
def test_si_la_clave_cambia_a_mitad_del_ingreso_vale_la_nueva(clave, esperado, cuenta, ingresar, monkeypatch):
    usuario, codigo = cuenta()
    comprobar, nuevo = services.check_password, make_password(NUEVA)

    def cambia_despues(*argumentos):
        resultado = comprobar(*argumentos)
        Usuario.objects.filter(pk=usuario.pk).update(password_hash=nuevo)
        return resultado

    monkeypatch.setattr(services, "check_password", cambia_despues)
    assert ingresar(codigo(), clave=clave).status_code == esperado


# --- Un JSON mal formado nunca da 500 ---


@pytest.mark.parametrize("cuerpo", ["[" * 100_000, '{"correo":' * 100_000, "{", "[]", "null", ""])
@pytest.mark.parametrize(("ruta", "esperado"), [("ingresar", 401), ("confirmar-recuperacion", 400)])
def test_un_json_mal_formado_no_da_500(ruta, esperado, cuerpo, db):
    respuesta = APIClient(raise_request_exception=False).post(
        f"{RUTA}{ruta}/", cuerpo, content_type="application/json"
    )
    assert respuesta.status_code == esperado, respuesta.content


# --- 20. JWT falsificados, en la validación que usan los nueve servicios ---


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def _firmar(claims, llave=None) -> str:
    return jwt.encode(claims, llave or settings.JWT_PRIVATE_KEY, algorithm="RS256")


def _hs256_con_la_publica(claims) -> str:
    # A mano: PyJWT se niega a firmar así, pero un atacante no usa PyJWT.
    mensaje = f"{_b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())}.{_b64(json.dumps(claims).encode())}"
    firma = hmac.new(settings.JWT_PUBLIC_KEY.encode(), mensaje.encode(), hashlib.sha256).digest()
    return f"{mensaje}.{_b64(firma)}"


def _sin_volver_a_firmar(claims, **cambios) -> str:
    cabecera, _, firma = _firmar(claims).split(".")
    return f"{cabecera}.{_b64(json.dumps({**claims, **cambios}).encode())}.{firma}"


def _sin(claims, campo) -> str:
    return _firmar({k: v for k, v in claims.items() if k != campo})


FALSOS = {
    "sin firma": lambda c: jwt.encode(c, None, algorithm="none"),
    "HS256 con la llave pública": _hs256_con_la_publica,
    "firmado con otra llave": lambda c: _firmar(c, rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    "rol cambiado": lambda c: _sin_volver_a_firmar(c, rol="ADMIN_SISTEMA", institucion_id=None),
    "plantel cambiado": lambda c: _sin_volver_a_firmar(c, institucion_id=8),
    "refresh": lambda c: _firmar({**c, "token_type": "refresh"}),
    "iat futuro": lambda c: _firmar({**c, "iat": c["iat"] + 60, "exp": c["exp"] + 60}),
    "vencido": lambda c: _firmar({**c, "iat": c["iat"] - 901, "exp": c["exp"] - 901}),
    "vida de más": lambda c: _firmar({**c, "exp": c["exp"] + 1}),
    "step_up de 15 minutos": lambda c: _firmar({**c, "step_up": True}),
    "step_up como texto": lambda c: _firmar({**c, "step_up": "true"}),
    "rol desconocido": lambda c: _firmar({**c, "rol": "ROOT"}),
    "padre sin plantel": lambda c: _firmar({**c, "institucion_id": None}),
    "administrador del sistema con plantel": lambda c: _firmar({**c, "rol": "ADMIN_SISTEMA"}),
    "sin exp": lambda c: _sin(c, "exp"),
    "sin iat": lambda c: _sin(c, "iat"),
    "sin jti": lambda c: _sin(c, "jti"),
    "vacío": lambda c: "",
}


@pytest.fixture
def claims():
    ahora = int(time.time())
    return {
        "sub": "1", "perfil_id": "45", "rol": "PADRE", "institucion_id": 7, "token_type": "access",
        "jti": "a1", "iat": ahora, "exp": ahora + 900, "step_up": False,
    }


@pytest.fixture
def entra(redis_falso, monkeypatch):
    monkeypatch.setattr(jwt_auth, "_redis", redis_falso)

    def _entra(token) -> bool:
        peticion = SimpleNamespace(headers={"Authorization": f"Bearer {token}"})
        try:
            return BearerJWTAuthentication().authenticate(peticion) is not None
        except AuthenticationFailed:
            return False

    return _entra


def test_un_access_correcto_entra_hasta_que_se_revoca(claims, entra, redis_falso):
    token = _firmar(claims)
    assert entra(token)
    redis_falso.set(jwt_auth.clave_jti_revocado(claims["jti"]), "1", ex=900)
    assert not entra(token)


@pytest.mark.parametrize("falso", FALSOS)
def test_un_jwt_falsificado_no_entra(falso, claims, entra):
    assert not entra(FALSOS[falso](claims))
