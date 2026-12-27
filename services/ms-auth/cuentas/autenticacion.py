from rest_framework.authentication import BaseAuthentication

from cuentas import tokens
from cuentas.errores import SesionInvalida


class AccessVigente(BaseAuthentication):
    """Exige un access en `Authorization: Bearer`. `request.user` son sus claims."""

    def authenticate(self, request):
        cabecera = request.headers.get("Authorization", "")
        if not cabecera.startswith("Bearer "):
            raise SesionInvalida
        return tokens.leer(cabecera.removeprefix("Bearer ").strip(), "access"), None
