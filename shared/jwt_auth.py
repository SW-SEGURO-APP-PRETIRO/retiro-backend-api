"""Validación de JWT compartida por los nueve microservicios, según contracts/jwt.md.

Cada servicio solo necesita la llave PÚBLICA de ms-auth (JWT_PUBLIC_KEY en settings).
Nunca llama a ms-auth para validar un token: todo se verifica localmente, en memoria.
"""
import logging

import jwt
import redis
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

logger = logging.getLogger(__name__)

ROLES_VALIDOS = {"ADMIN_SISTEMA", "ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"}
_redis = None


def _cliente_redis():
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(
            settings.REDIS_URL, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
        )
    return _redis


class Usuario:
    """Representa al usuario autenticado, reconstruido desde los claims del JWT (FIA_USB.1)."""

    is_authenticated = True

    def __init__(self, claims: dict):
        self.id = claims["sub"]
        self.usuario_id = claims["sub"]
        self.perfil_id = claims.get("perfil_id")
        self.rol = claims["rol"]
        self.institucion_id = claims.get("institucion_id")
        self.jti = claims["jti"]
        self.step_up = bool(claims.get("step_up", False))


def _jti_revocado(jti: str) -> bool:
    try:
        return bool(_cliente_redis().sismember("jti_revocados", jti))
    except Exception as exc:  # noqa: BLE001
        logger.warning("No se pudo verificar jti_revocados en Redis; se rechaza la petición (fail-closed).", exc_info=True)
        raise AuthenticationFailed("No se pudo verificar el estado de revocación del token") from exc


class JWTAuthentication(BaseAuthentication):
    def authenticate(self, request):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return None

        token = auth_header.removeprefix("Bearer ").strip()
        try:
            claims = jwt.decode(
                token,
                settings.JWT_PUBLIC_KEY,
                algorithms=["RS256"],
                options={"require": ["exp", "sub", "rol", "jti", "token_type"]},
            )
        except jwt.InvalidTokenError as exc:
            raise AuthenticationFailed(f"Token inválido: {exc}")

        if claims.get("token_type") != "access":
            raise AuthenticationFailed("Se requiere un access token, no un refresh token")
        rol = claims.get("rol")
        if not isinstance(rol, str) or rol not in ROLES_VALIDOS:
            raise AuthenticationFailed("Rol de token inválido")
        if not isinstance(claims["sub"], str) or not claims["sub"] or not isinstance(claims["jti"], str) or not claims["jti"]:
            raise AuthenticationFailed("Claims de identidad inválidos")

        institucion_id = claims.get("institucion_id")
        if rol == "ADMIN_SISTEMA":
            if institucion_id is not None:
                raise AuthenticationFailed("ADMIN_SISTEMA no debe pertenecer a una institución")
        elif not isinstance(institucion_id, int) or isinstance(institucion_id, bool):
            raise AuthenticationFailed("institucion_id inválido en el token")

        perfil_id = claims.get("perfil_id")
        if perfil_id is not None and (not isinstance(perfil_id, int) or isinstance(perfil_id, bool)):
            raise AuthenticationFailed("perfil_id inválido en el token")

        if _jti_revocado(claims["jti"]):
            raise AuthenticationFailed("Sesión revocada")

        return (Usuario(claims), token)


class RolePermission(BasePermission):
    """Uso: permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA")]"""

    def __init__(self, *roles_permitidos: str):
        self.roles_permitidos = roles_permitidos

    def __call__(self):
        return self

    def has_permission(self, request, view) -> bool:
        return getattr(request.user, "rol", None) in self.roles_permitidos


class RequiereReautenticacion(BasePermission):
    """Para acciones delicadas: exige que el JWT traiga step_up=true (ver contracts/jwt.md)."""

    def has_permission(self, request, view) -> bool:
        return bool(getattr(request.user, "step_up", False))
