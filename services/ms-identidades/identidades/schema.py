"""Describe BearerJWTAuthentication en el OpenAPI. Se carga desde IdentidadesConfig.ready()."""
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
