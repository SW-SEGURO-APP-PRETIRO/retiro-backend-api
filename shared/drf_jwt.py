"""Helpers DRF/OpenAPI sobre shared.jwt_auth sin modificar shared/jwt_auth.py."""
import jwt
from django.conf import settings
from rest_framework.exceptions import AuthenticationFailed

from shared.jwt_auth import JWTAuthentication

ROLES_VALIDOS = frozenset(
    {
        "ADMIN_SISTEMA",
        "ADMIN_ESCOLAR",
        "PADRE",
        "GUARDIA",
        "CUIDADOR_FIJO",
    }
)
ROLES_INSTITUCIONALES = frozenset({"ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"})


def entero_positivo(valor) -> int | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        return None
    return numero if numero > 0 else None


def obtener_usuario_id(user) -> int | None:
    return entero_positivo(getattr(user, "id", None))


def obtener_institucion_id_usuario(user) -> int | None:
    return entero_positivo(getattr(user, "institucion_id", None))


def obtener_perfil_id(request) -> int | None:
    """Obtiene perfil_id desde request.user o desde el JWT verificado en request.auth."""
    directo = entero_positivo(getattr(request.user, "perfil_id", None))
    if directo is not None:
        return directo

    token = getattr(request, "auth", None)
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    except jwt.InvalidTokenError:
        return None
    return entero_positivo(claims.get("perfil_id"))


class BearerJWTAuthentication(JWTAuthentication):
    """Autenticación JWT RS256: un rol desconocido falla con 401 (no 403)."""

    def authenticate(self, request):
        resultado = super().authenticate(request)
        if resultado is None:
            return None
        usuario, token = resultado
        if getattr(usuario, "rol", None) not in ROLES_VALIDOS:
            raise AuthenticationFailed("Rol fuera de la lista autorizada.")
        return usuario, token

    def authenticate_header(self, request) -> str:
        return 'Bearer realm="api"'


try:
    from drf_spectacular.extensions import OpenApiAuthenticationExtension
except ImportError:  # pragma: no cover
    pass
else:

    class BearerJWTAuthenticationScheme(OpenApiAuthenticationExtension):
        target_class = "shared.drf_jwt.BearerJWTAuthentication"
        name = "BearerJWT"

        def get_security_definition(self, auto_schema):
            return {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
                "description": "Token JWT RS256 emitido por ms-auth (ver contracts/jwt.md).",
            }

    class SharedJWTAuthenticationScheme(OpenApiAuthenticationExtension):
        target_class = "shared.jwt_auth.JWTAuthentication"
        name = "BearerJWT"

        def get_security_definition(self, auto_schema):
            return {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
                "description": "Token JWT RS256 emitido por ms-auth (ver contracts/jwt.md).",
            }
