"""Describe shared.jwt_auth.JWTAuthentication para drf-spectacular (BE-4.7).

Sin esto, el OpenAPI de cada microservicio no dice que sus endpoints protegidos
necesitan un `Authorization: Bearer <access>` -- cada servicio que publique su
esquema solo necesita importar este módulo una vez (p. ej. en config/urls.py,
donde ya se importa drf_spectacular) para que quede registrado.
"""
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class JWTAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "shared.jwt_auth.JWTAuthentication"
    name = "JWTAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "Access token emitido por ms-auth (ver contracts/jwt.md).",
        }
