"""Autenticación JWT del WebSocket, según contracts/jwt.md.

El access va en el primer mensaje JSON. No se lee de la URL. Si el query string
trae `token`, la conexión se rechaza: ese valor no es credencial.
"""
import logging
from urllib.parse import parse_qs

import jwt
import redis
from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.conf import settings

from shared.jwt_auth import Usuario

logger = logging.getLogger(__name__)

ROLES = frozenset({"ADMIN_SISTEMA", "ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"})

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


def _jti_revocado(jti: str) -> bool:
    """True si el jti está revocado. Si Redis no responde, no podemos confirmar que
    NO esté revocado: por seguridad se rechaza la conexión (fail-closed), en vez de
    dejar pasar un token potencialmente revocado o colgar el handshake sin límite."""
    try:
        return bool(_cliente_redis().sismember("jti_revocados", jti))
    except Exception:  # noqa: BLE001
        logger.warning("No se pudo verificar jti_revocados en Redis; se rechaza la conexión WS.", exc_info=True)
        return True


@database_sync_to_async
def _usuario_desde_token(token: str) -> Usuario | None:
    try:
        claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    except jwt.InvalidTokenError:
        return None
    if claims.get("token_type") != "access":
        return None
    if claims.get("rol") not in ROLES:
        return None
    if not isinstance(claims.get("step_up"), bool):
        return None
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        return None
    if not isinstance(claims.get("jti"), str) or not claims["jti"]:
        return None
    if not isinstance(claims.get("perfil_id"), str) or not claims["perfil_id"]:
        return None
    if "institucion_id" not in claims:
        return None
    institucion = claims["institucion_id"]
    if claims["rol"] == "ADMIN_SISTEMA":
        if institucion is not None:
            return None
    elif type(institucion) is not int:
        return None
    if _jti_revocado(claims["jti"]):
        return None
    return Usuario(claims)


class JWTAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        query = parse_qs((scope.get("query_string") or b"").decode("utf-8", "replace"))
        # Aunque el valor venga vacío, `token` en la URL no autentica.
        scope["token_en_url"] = "token" in query
        scope["user"] = None
        return await super().__call__(scope, receive, send)


def JWTAuthMiddlewareStack(inner):
    return JWTAuthMiddleware(inner)
