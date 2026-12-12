"""Validación JWT del primer mensaje de autenticación WebSocket."""
import time

import jwt
import pytest
from django.conf import settings

from core import ws_auth
from core.ws_auth import _jti_revocado, _usuario_desde_token

pytestmark = pytest.mark.django_db


def _token(**extra) -> str:
    claims = {
        "sub": "1",
        "rol": "PADRE",
        "institucion_id": 4,
        "jti": "jti-de-prueba",
        "token_type": "access",
        "exp": int(time.time()) + 300,
    }
    claims.update(extra)
    return jwt.encode(claims, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")


@pytest.mark.asyncio
async def test_token_valido_autentica_al_usuario(monkeypatch):
    monkeypatch.setattr(ws_auth, "_jti_revocado", lambda jti: False)
    usuario = await _usuario_desde_token(_token())
    assert usuario is not None
    assert usuario.id == "1"
    assert usuario.institucion_id == 4


@pytest.mark.asyncio
async def test_token_invalido_no_autentica():
    assert await _usuario_desde_token("esto-no-es-un-jwt") is None


@pytest.mark.asyncio
async def test_token_de_refresh_no_autentica():
    assert await _usuario_desde_token(_token(token_type="refresh")) is None


@pytest.mark.asyncio
async def test_token_sin_claims_obligatorios_no_autentica():
    assert await _usuario_desde_token(_token(jti=None)) is None


@pytest.mark.asyncio
async def test_token_con_rol_o_institucion_invalidos_no_autentica():
    assert await _usuario_desde_token(_token(rol=["ADMIN_SISTEMA"])) is None
    assert await _usuario_desde_token(_token(institucion_id="4")) is None
    assert await _usuario_desde_token(_token(perfil_id="45")) is None


@pytest.mark.asyncio
async def test_token_con_perfil_id_propaga_identidad(monkeypatch):
    monkeypatch.setattr(ws_auth, "_jti_revocado", lambda jti: False)
    usuario = await _usuario_desde_token(_token(perfil_id=45))
    assert usuario is not None
    assert usuario.usuario_id == "1"
    assert usuario.perfil_id == 45


@pytest.mark.asyncio
async def test_token_revocado_no_autentica(monkeypatch):
    monkeypatch.setattr(ws_auth, "_jti_revocado", lambda jti: True)
    assert await _usuario_desde_token(_token()) is None


def test_jti_revocado_falla_cerrado_si_redis_no_responde(monkeypatch):
    """Fix: si Redis no responde, no se puede confirmar que el jti NO esté
    revocado, así que se rechaza la conexión en vez de dejarla pasar o colgarse."""

    def _redis_roto():
        raise ConnectionError("Redis no disponible")

    monkeypatch.setattr(ws_auth, "_cliente_redis", _redis_roto)
    assert _jti_revocado("cualquier-jti") is True
