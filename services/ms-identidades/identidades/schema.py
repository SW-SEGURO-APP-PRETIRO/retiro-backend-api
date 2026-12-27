"""Describe las dos autenticaciones en el OpenAPI. Se carga desde IdentidadesConfig.ready()."""
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class BearerJWTAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "identidades.authentication.BearerJWTAuthentication"
    name = "BearerJWT"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "Access RS256 emitido por ms-auth (ver contracts/jwt.md).",
        }


class TokenServicioInternoScheme(OpenApiAuthenticationExtension):
    target_class = "identidades.authentication.TokenServicioInterno"
    name = "TokenServicioInterno"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-Internal-Service-Token",
            "description": "Token compartido entre servicios (`INTERNAL_SERVICE_TOKEN`). Nunca lo envía una app.",
        }
