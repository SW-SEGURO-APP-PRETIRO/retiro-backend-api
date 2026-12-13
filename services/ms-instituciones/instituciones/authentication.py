"""Adaptador local sobre shared.jwt_auth.JWTAuthentication.

Sin modificar shared/jwt_auth.py, agrega `authenticate_header` para que DRF
devuelva HTTP 401 ante tokens inválidos o revocados y rechaza roles fuera
de la lista cerrada (contracts/jwt.md / RS-18).
"""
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
