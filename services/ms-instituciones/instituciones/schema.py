"""Extensión de drf-spectacular para documentar BearerJWTAuthentication y JWTAuthentication."""
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class BearerJWTAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "instituciones.authentication.BearerJWTAuthentication"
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
