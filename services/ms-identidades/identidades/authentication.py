"""Adaptador de shared.jwt_auth para este servicio."""
from rest_framework.exceptions import AuthenticationFailed

from shared.jwt_auth import JWTAuthentication


class BearerJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        resultado = super().authenticate(request)
        # Las tablas guardan `usuario_id` como entero; `sub` llega como texto.
        if resultado is not None and not _es_id(resultado[0].id):
            raise AuthenticationFailed("Token inválido.")
        return resultado

    def authenticate_header(self, request) -> str:
        # Sin este método DRF responde 403, y contracts/jwt.md exige 401.
        return 'Bearer realm="api"'


def _es_id(valor) -> bool:
    return isinstance(valor, str) and valor.isascii() and valor.isdigit()
