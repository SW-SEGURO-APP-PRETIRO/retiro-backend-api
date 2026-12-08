"""Autenticación JWT para el handshake WebSocket (HU-25 a HU-28).

El monolito usaba sesiones de Django (AuthMiddlewareStack), que no aplica aquí: todo
el proyecto se autentica con JWT (shared/jwt_auth.py). El navegador no puede mandar
un header Authorization en la conexión WS, así que el token viaja en el query string:
    wss://.../ws/notificaciones/?token=<access_token>
"""
from urllib.parse import parse_qs

import jwt
import redis
from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.conf import settings

from shared.jwt_auth import Usuario

_redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)


def _jti_revocado(jti: str) -> bool:
    return bool(_redis.sismember("jti_revocados", jti))


@database_sync_to_async
def _usuario_desde_token(token: str) -> Usuario | None:
    try:
        claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    except jwt.InvalidTokenError:
        return None
    if claims.get("token_type") != "access":
        return None
    if _jti_revocado(claims["jti"]):
        return None
    return Usuario(claims)


class JWTAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        query = parse_qs((scope.get("query_string") or b"").decode())
        token = query.get("token", [None])[0]
        scope["user"] = await _usuario_desde_token(token) if token else None
        return await super().__call__(scope, receive, send)


def JWTAuthMiddlewareStack(inner):
    return JWTAuthMiddleware(inner)
