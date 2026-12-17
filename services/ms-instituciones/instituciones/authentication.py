"""Autenticación JWT RS256: un rol desconocido falla la autenticación (401) y no el permiso (403)."""
from rest_framework.exceptions import AuthenticationFailed

from instituciones.permissions import ROLES_VALIDOS
from shared.jwt_auth import JWTAuthentication


class BearerJWTAuthentication(JWTAuthentication):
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
