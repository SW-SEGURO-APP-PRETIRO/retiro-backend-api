"""Validación de JWT compartida por los nueve microservicios, según contracts/jwt.md.

Cada servicio solo necesita la llave PÚBLICA de ms-auth (JWT_PUBLIC_KEY en settings).
Nunca llama a ms-auth para validar un token: todo se verifica localmente, en memoria.
"""
import time

import jwt
import redis
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from shared.jwt_plazos import ROLES_CERRADOS, VIDA_ACCESS_SEGUNDOS, VIDA_STEP_UP_SEGUNDOS

_redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)


def _entero(valor) -> bool:
    # bool es subclase de int: True no es un timestamp ni un id de plantel.
    return type(valor) is int


class Usuario:
    """Representa al usuario autenticado, reconstruido desde los claims del JWT."""

    is_authenticated = True

    def __init__(self, claims: dict):
        self.id = claims["sub"]
        self.perfil_id = claims["perfil_id"]
        self.rol = claims["rol"]
        self.institucion_id = claims.get("institucion_id")
        self.jti = claims["jti"]
        self.exp = claims["exp"]
        self.step_up = claims["step_up"]


def validar_access(claims: dict) -> None:
    """Reglas de contracts/jwt.md para un access. No mira la revocación del jti."""
    if claims.get("token_type") != "access":
        raise AuthenticationFailed("Se requiere un access token, no un refresh token")
    if claims.get("rol") not in ROLES_CERRADOS:
        raise AuthenticationFailed("Rol no permitido")
    if not isinstance(claims.get("step_up"), bool):
        raise AuthenticationFailed("Token inválido")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise AuthenticationFailed("Token inválido")
    if not isinstance(claims.get("perfil_id"), str) or not claims["perfil_id"]:
        raise AuthenticationFailed("Token inválido")
    if not isinstance(claims.get("jti"), str) or not claims["jti"]:
        raise AuthenticationFailed("Token inválido")
    if not _entero(claims.get("iat")) or not _entero(claims.get("exp")):
        raise AuthenticationFailed("Token inválido")
    # Sin holgura: un iat futuro alargaría el access más allá de los 900 s.
    if claims["iat"] > int(time.time()):
        raise AuthenticationFailed("Token inválido")
    vida = claims["exp"] - claims["iat"]
    vida_esperada = VIDA_STEP_UP_SEGUNDOS if claims["step_up"] else VIDA_ACCESS_SEGUNDOS
    if vida != vida_esperada:
        raise AuthenticationFailed("Token inválido")
    if "institucion_id" not in claims:
        raise AuthenticationFailed("Token inválido")
    institucion = claims["institucion_id"]
    if claims["rol"] == "ADMIN_SISTEMA":
        if institucion is not None:
            raise AuthenticationFailed("Token inválido")
    elif not _entero(institucion):
        raise AuthenticationFailed("Token inválido")


def clave_jti_revocado(jti: str) -> str:
    # Redis no guarda un TTL por miembro de un set. Una clave por token sí expira.
    return f"jti_revocado:{jti}"


def _jti_revocado(jti: str) -> bool:
    return bool(_redis.exists(clave_jti_revocado(jti)))


class JWTAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        # Sin este método DRF convierte AuthenticationFailed en 403.
        return "Bearer"

    def authenticate(self, request):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return None

        token = auth_header.removeprefix("Bearer ").strip()
        try:
            claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
        except jwt.InvalidTokenError as exc:
            raise AuthenticationFailed(f"Token inválido: {exc}")

        validar_access(claims)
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
        return getattr(request.user, "step_up", False) is True
