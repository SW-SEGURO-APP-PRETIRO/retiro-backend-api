"""Valida los JWT enviados en el primer mensaje de una conexión WebSocket."""
import logging

import jwt
import redis
from channels.db import database_sync_to_async
from django.conf import settings

from shared.jwt_auth import Usuario

logger = logging.getLogger(__name__)

ROLES_VALIDOS = {"ADMIN_SISTEMA", "ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"}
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
def _usuario_desde_token(token: str | None) -> Usuario | None:
    if not isinstance(token, str) or not token:
        return None
    try:
        claims = jwt.decode(
            token,
            settings.JWT_PUBLIC_KEY,
            algorithms=["RS256"],
            options={"require": ["exp", "sub", "rol", "jti", "token_type"]},
        )
    except jwt.InvalidTokenError:
        return None
    rol = claims.get("rol")
    if claims["token_type"] != "access" or not isinstance(rol, str) or rol not in ROLES_VALIDOS:
        return None
    if not isinstance(claims["sub"], str) or not claims["sub"] or not isinstance(claims["jti"], str):
        return None

    institucion_id = claims.get("institucion_id")
    if rol == "ADMIN_SISTEMA":
        if institucion_id is not None:
            return None
    elif not isinstance(institucion_id, int) or isinstance(institucion_id, bool):
        return None

    perfil_id = claims.get("perfil_id")
    if perfil_id is not None and (not isinstance(perfil_id, int) or isinstance(perfil_id, bool)):
        return None

    if not claims["jti"] or _jti_revocado(claims["jti"]):
        return None
    return Usuario(claims)
