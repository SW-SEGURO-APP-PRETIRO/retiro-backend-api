"""Validación de JWT compartida por los nueve microservicios, según contracts/jwt.md.

Cada servicio solo necesita la llave PÚBLICA de ms-auth (JWT_PUBLIC_KEY en settings).
Nunca llama a ms-auth para validar un token: todo se verifica localmente, en memoria.
"""
import jwt
import redis
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

_redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)


class Usuario:
    """Representa al usuario autenticado, reconstruido desde los claims del JWT."""

    is_authenticated = True

    def __init__(self, claims: dict):
        self.id = claims["sub"]
        self.rol = claims["rol"]
        self.institucion_id = claims.get("institucion_id")
        self.jti = claims["jti"]
        self.step_up = claims.get("step_up", False)


def _jti_revocado(jti: str) -> bool:
    return bool(_redis.sismember("jti_revocados", jti))


class JWTAuthentication(BaseAuthentication):
    def authenticate(self, request):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return None

        token = auth_header.removeprefix("Bearer ").strip()
        try:
            claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
        except jwt.InvalidTokenError as exc:
            raise AuthenticationFailed(f"Token inválido: {exc}")

        if claims.get("token_type") != "access":
            raise AuthenticationFailed("Se requiere un access token, no un refresh token")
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
