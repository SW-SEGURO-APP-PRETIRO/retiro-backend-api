"""Autenticación JWT del handshake WebSocket (core/ws_auth.py). Antes de esta
revisión no existía ningún test de este módulo: los tests del consumer inyectan
scope["user"] directamente, sin pasar por el middleware real."""
import time
from pathlib import Path

import jwt
import pytest

from core import ws_auth
from core.ws_auth import _jti_revocado, _usuario_desde_token

_CLAVE_PRIVADA_PATH = Path(__file__).resolve().parents[3] / "shared" / "keys" / "jwt_private.pem"
_CLAVE_PRIVADA = _CLAVE_PRIVADA_PATH.read_text()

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
    return jwt.encode(claims, _CLAVE_PRIVADA, algorithm="RS256")


@pytest.mark.asyncio
async def test_token_valido_autentica_al_usuario():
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
