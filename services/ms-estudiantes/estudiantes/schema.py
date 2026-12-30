"""Describe el token interno en el OpenAPI. Se carga desde EstudiantesConfig.ready()."""
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class TokenServicioInternoScheme(OpenApiAuthenticationExtension):
    target_class = "estudiantes.authentication.TokenServicioInterno"
    name = "TokenServicioInterno"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-Internal-Service-Token",
            "description": "Token compartido entre servicios (`INTERNAL_SERVICE_TOKEN`). Nunca lo envía una app.",
        }
