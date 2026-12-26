"""Autenticación interna por token compartido entre microservicios (`INTERNAL_SERVICE_TOKEN`)."""
import hmac

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

CABECERA_INTERNA = "X-Internal-Service-Token"


class ServicioInterno:
    """Otro microservicio, no una persona. Solo accede a rutas `/internos/`."""

    is_authenticated = True
    rol = None
    institucion_id = None


class TokenServicioInterno(BaseAuthentication):
    """Valida `X-Internal-Service-Token` con `hmac.compare_digest`. Sin token configurado, falla cerrado."""

    def authenticate(self, request):
        recibido = request.headers.get(CABECERA_INTERNA)
        if recibido is None:
            return None
        esperado = (getattr(settings, "INTERNAL_SERVICE_TOKEN", "") or "").strip()
        if not esperado or not hmac.compare_digest(recibido.encode("utf-8"), esperado.encode("utf-8")):
            raise AuthenticationFailed("Token de servicio inválido.")
        return ServicioInterno(), None

    def authenticate_header(self, request) -> str:
        return f'{CABECERA_INTERNA} realm="internos"'


try:
    from drf_spectacular.extensions import OpenApiAuthenticationExtension
except ImportError:  # pragma: no cover
    pass
else:

    class TokenServicioInternoScheme(OpenApiAuthenticationExtension):
        target_class = "instituciones.authentication.TokenServicioInterno"
        name = "TokenServicioInterno"

        def get_security_definition(self, auto_schema):
            return {
                "type": "apiKey",
                "in": "header",
                "name": CABECERA_INTERNA,
                "description": "Token compartido entre servicios (`INTERNAL_SERVICE_TOKEN`). Nunca lo envía una app.",
            }
