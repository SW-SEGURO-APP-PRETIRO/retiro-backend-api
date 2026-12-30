"""Token de los servicios internos. El JWT de una persona no entra a estas rutas."""
import hmac

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

CABECERA_INTERNA = "X-Internal-Service-Token"


class ServicioInterno:
    """Otro microservicio, no una persona."""

    is_authenticated = True
    rol = None
    institucion_id = None


class TokenServicioInterno(BaseAuthentication):
    """Sin token configurado, no entra nadie."""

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
