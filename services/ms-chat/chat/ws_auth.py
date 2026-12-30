"""Validación del access en el WebSocket, según contracts/jwt.md."""
import logging
from urllib.parse import unquote_plus

import jwt
import redis
from django.conf import settings
from rest_framework.exceptions import AuthenticationFailed

from shared import jwt_auth

logger = logging.getLogger(__name__)


def url_trae_token(query_string: bytes) -> bool:
    """True si la URL nombra `token`, con valor o sin él. parse_qs no ve un `token` suelto."""
    partes = query_string.decode("utf-8", "replace").split("&")
    return any(unquote_plus(parte.partition("=")[0]) == "token" for parte in partes)


def jti_revocado(jti: str) -> bool:
    """Sin Redis no se sabe si está revocado: cuenta como revocado."""
    try:
        return jwt_auth._jti_revocado(jti)
    except redis.RedisError:
        logger.warning("No se pudo comprobar la revocación en Redis; se rechaza el access.")
        return True


def usuario_desde_access(token: str) -> jwt_auth.Usuario | None:
    try:
        claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
        jwt_auth.validar_access(claims)
    except (jwt.InvalidTokenError, AuthenticationFailed):
        return None
    return None if jti_revocado(claims["jti"]) else jwt_auth.Usuario(claims)
