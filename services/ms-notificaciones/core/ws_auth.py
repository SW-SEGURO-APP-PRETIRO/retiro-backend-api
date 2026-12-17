"""Autenticación JWT del WebSocket, según contracts/jwt.md.

El access va en el primer mensaje JSON. No se lee de la URL. Si el query string
trae `token`, la conexión se rechaza: ese valor no es credencial.
"""
import logging
from urllib.parse import unquote_plus

import jwt
import redis
from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.conf import settings

from rest_framework.exceptions import AuthenticationFailed

from shared.jwt_auth import Usuario, clave_jti_revocado, validar_access

logger = logging.getLogger(__name__)

_redis = None


def _cliente_redis():
    # Construido en el primer uso (no al importar el módulo) para que los tests
    # puedan reemplazar redis.Redis.from_url antes de que se cree el cliente real.
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(
            settings.REDIS_URL, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
        )
    return _redis


def consulta_trae_token(consulta: str) -> bool:
    """True si la query nombra la clave `token`, con o sin valor.

    parse_qs tira los valores vacíos y no ve un `token` suelto. El contrato
    cierra en ambos casos y no usa el valor.
    """
    for parte in consulta.split("&"):
        if not parte:
            continue
        nombre, _, _valor = parte.partition("=")
        if unquote_plus(nombre) == "token":
            return True
    return False


def _jti_revocado(jti: str) -> bool:
    """True si el jti está revocado. Si Redis no responde, no podemos confirmar que
    NO esté revocado: por seguridad se rechaza la conexión (fail-closed), en vez de
    dejar pasar un token potencialmente revocado o colgar el handshake sin límite."""
    try:
        return bool(_cliente_redis().exists(clave_jti_revocado(jti)))
    except Exception:  # noqa: BLE001
        logger.warning("No se pudo verificar jti_revocado en Redis; se rechaza la conexión WS.", exc_info=True)
        return True


@database_sync_to_async
def _usuario_desde_token(token: str) -> Usuario | None:
    try:
        claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    except jwt.InvalidTokenError:
        return None
    try:
        validar_access(claims)
    except AuthenticationFailed:
        return None
    if _jti_revocado(claims["jti"]):
        return None
    return Usuario(claims)


class JWTAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        consulta = (scope.get("query_string") or b"").decode("utf-8", "replace")
        # Aunque el valor venga vacío, o la clave vaya sola, `token` no autentica.
        scope["token_en_url"] = consulta_trae_token(consulta)
        scope["user"] = None
        return await super().__call__(scope, receive, send)


def JWTAuthMiddlewareStack(inner):
    return JWTAuthMiddleware(inner)
