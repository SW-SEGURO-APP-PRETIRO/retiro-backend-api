"""Autenticación de este servicio: el JWT de shared y el token de los servicios internos."""
import hmac

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from shared.jwt_auth import JWTAuthentication

CABECERA_INTERNA = "X-Internal-Service-Token"


class BearerJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        resultado = super().authenticate(request)
        if resultado is None:
            return None
        usuario, _ = resultado
        # Las tablas guardan ambos como enteros; en el token llegan como texto.
        if not (_es_id(usuario.id) and _es_id(usuario.perfil_id)):
            raise AuthenticationFailed("Token inválido.")
        return resultado


class ServicioInterno:
    """Otro microservicio, no una persona. Solo entra a las rutas `/internos/`."""

    is_authenticated = True
    rol = None
    institucion_id = None


class TokenServicioInterno(BaseAuthentication):
    """Misma cabecera que usa ms-instituciones con ms-auth. Sin token configurado, no entra nadie."""

    def authenticate(self, request):
        recibido = request.headers.get(CABECERA_INTERNA)
        if recibido is None:
            return None
        esperado = settings.INTERNAL_SERVICE_TOKEN
        if not esperado or not hmac.compare_digest(recibido.encode(), esperado.encode()):
            raise AuthenticationFailed("Token de servicio inválido.")
        return ServicioInterno(), None

    def authenticate_header(self, request) -> str:
        return f'{CABECERA_INTERNA} realm="internos"'


def _es_id(valor) -> bool:
    return isinstance(valor, str) and valor.isascii() and valor.isdigit()
