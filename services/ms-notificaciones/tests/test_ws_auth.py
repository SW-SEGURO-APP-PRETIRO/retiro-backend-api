"""Autenticación JWT del handshake WebSocket (core/ws_auth.py).

El consumer no mira scope["user"]: el primer mensaje es la única credencial.
Estos tests cubren la firma y el middleware, que borra cualquier usuario previo.
"""
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from rest_framework.exceptions import AuthenticationFailed

from core import ws_auth
from core.ws_auth import _jti_revocado, _usuario_desde_token
from shared.jwt_auth import JWTAuthentication, validar_access


def _par_de_prueba():
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    privada = clave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    publica = clave.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return privada, publica.decode()


_CLAVE_PRIVADA, _CLAVE_PUBLICA = _par_de_prueba()


@pytest.fixture(autouse=True)
def _llave_publica(settings):
    settings.JWT_PUBLIC_KEY = _CLAVE_PUBLICA

pytestmark = pytest.mark.django_db


def _token(**extra) -> str:
    ahora = int(time.time())
    claims = {
        "sub": "1",
        "perfil_id": "45",
        "rol": "PADRE",
        "institucion_id": 4,
        "jti": "jti-de-prueba",
        "token_type": "access",
        "step_up": False,
        "iat": ahora,
        "exp": ahora + 900,
    }
    claims.update(extra)
    if "exp" not in extra and claims.get("step_up") is True:
        claims["exp"] = claims["iat"] + 300
    return jwt.encode(claims, _CLAVE_PRIVADA, algorithm="RS256")


@pytest.mark.asyncio
async def test_token_valido_autentica_al_usuario():
    usuario = await _usuario_desde_token(_token())
    assert usuario is not None
    assert usuario.id == "1"
    assert usuario.perfil_id == "45"
    assert usuario.institucion_id == 4


@pytest.mark.asyncio
async def test_token_invalido_no_autentica():
    assert await _usuario_desde_token("esto-no-es-un-jwt") is None


@pytest.mark.asyncio
async def test_token_de_refresh_no_autentica():
    assert await _usuario_desde_token(_token(token_type="refresh")) is None


@pytest.mark.asyncio
async def test_token_revocado_no_autentica(monkeypatch):
    monkeypatch.setattr(ws_auth, "_jti_revocado", lambda jti: True)
    assert await _usuario_desde_token(_token()) is None


@pytest.mark.asyncio
async def test_rol_fuera_de_la_lista_no_autentica():
    assert await _usuario_desde_token(_token(rol="OTRO")) is None


@pytest.mark.asyncio
async def test_step_up_ausente_no_autentica():
    assert await _usuario_desde_token(_token(step_up=None)) is None


@pytest.mark.asyncio
async def test_sin_iat_no_autentica():
    ahora = int(time.time())
    claims = {
        "sub": "1",
        "perfil_id": "45",
        "rol": "PADRE",
        "institucion_id": 4,
        "jti": "jti-de-prueba",
        "token_type": "access",
        "step_up": False,
        "exp": ahora + 900,
    }
    token = jwt.encode(claims, _CLAVE_PRIVADA, algorithm="RS256")
    assert await _usuario_desde_token(token) is None


@pytest.mark.asyncio
async def test_hs256_no_autentica():
    ahora = int(time.time())
    claims = {
        "sub": "1",
        "perfil_id": "45",
        "rol": "PADRE",
        "institucion_id": 4,
        "jti": "jti-de-prueba",
        "token_type": "access",
        "step_up": False,
        "iat": ahora,
        "exp": ahora + 900,
    }
    token = jwt.encode(claims, "secreto-de-prueba-hs256-32-bytes", algorithm="HS256")
    assert await _usuario_desde_token(token) is None


@pytest.mark.asyncio
async def test_vida_distinta_no_autentica():
    ahora = int(time.time())
    assert await _usuario_desde_token(_token(iat=ahora, exp=ahora + 60)) is None


def test_validar_access_rechaza_un_iat_futuro():
    """No pasa por jwt.decode: el rechazo vive en validar_access, sea cual sea PyJWT."""
    futuro = int(time.time()) + 3600
    claims = {
        "sub": "1",
        "perfil_id": "45",
        "rol": "PADRE",
        "institucion_id": 4,
        "jti": "jti-de-prueba",
        "token_type": "access",
        "step_up": False,
        "iat": futuro,
        "exp": futuro + 900,
    }
    with pytest.raises(AuthenticationFailed):
        validar_access(claims)


@pytest.mark.asyncio
async def test_iat_futuro_no_autentica():
    futuro = int(time.time()) + 3600
    assert await _usuario_desde_token(_token(iat=futuro, exp=futuro + 900)) is None


@pytest.mark.asyncio
async def test_step_up_de_300_segundos_autentica():
    usuario = await _usuario_desde_token(_token(step_up=True))
    assert usuario is not None
    assert usuario.step_up is True


@pytest.mark.asyncio
async def test_perfil_ausente_no_autentica():
    assert await _usuario_desde_token(_token(perfil_id="")) is None


@pytest.mark.asyncio
async def test_admin_sin_plantel_autentica():
    usuario = await _usuario_desde_token(_token(rol="ADMIN_SISTEMA", institucion_id=None))
    assert usuario is not None
    assert usuario.rol == "ADMIN_SISTEMA"
    assert usuario.institucion_id is None


@pytest.mark.asyncio
async def test_admin_con_plantel_no_autentica():
    assert await _usuario_desde_token(_token(rol="ADMIN_SISTEMA", institucion_id=4)) is None


@pytest.mark.asyncio
async def test_rol_de_plantel_sin_institucion_no_autentica():
    assert await _usuario_desde_token(_token(institucion_id=None)) is None
    assert await _usuario_desde_token(_token(institucion_id=True)) is None


@pytest.mark.asyncio
async def test_el_middleware_no_toma_el_token_de_la_url():
    visto = {}

    async def app(scope, receive, send):
        visto["user"] = scope.get("user")
        visto["token_en_url"] = scope.get("token_en_url")

    for consulta, trae_token in (
        (b"token=abc", True),
        (b"token=", True),
        (b"token", True),
        (b"token=&a=1", True),
        (b"", False),
        (b"a=1", False),
    ):
        await ws_auth.JWTAuthMiddleware(app)(
            {"type": "websocket", "query_string": consulta}, None, None
        )
        assert visto == {"user": None, "token_en_url": trae_token}


def test_el_401_anuncia_bearer():
    assert JWTAuthentication().authenticate_header(None) == "Bearer"


def test_jti_revocado_mira_la_clave_con_vencimiento():
    from shared.jwt_auth import clave_jti_revocado

    cliente = ws_auth._cliente_redis()
    assert _jti_revocado("todavia-no") is False
    cliente.set(clave_jti_revocado("ya"), "1", ex=30)
    assert _jti_revocado("ya") is True


def test_jti_revocado_falla_cerrado_si_redis_no_responde(monkeypatch):
    """Fix: si Redis no responde, no se puede confirmar que el jti NO esté
    revocado, así que se rechaza la conexión en vez de dejarla pasar o colgarse."""

    def _redis_roto():
        raise ConnectionError("Redis no disponible")

    monkeypatch.setattr(ws_auth, "_cliente_redis", _redis_roto)
    assert _jti_revocado("cualquier-jti") is True
