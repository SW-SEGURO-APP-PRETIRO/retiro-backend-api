"""Adaptador de shared.jwt_auth para este servicio."""
import jwt
from rest_framework.exceptions import AuthenticationFailed

from shared.jwt_auth import JWTAuthentication


class BearerJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        resultado = super().authenticate(request)
        if resultado is None:
            return None
        usuario, token = resultado
        if not hasattr(usuario, "perfil_id"):
            # `shared` todavía no expone este claim; lo añade el PR #56 y entonces sobra este
            # bloque. La firma del token ya se comprobó arriba.
            usuario.perfil_id = jwt.decode(token, options={"verify_signature": False}).get("perfil_id")
        # Las tablas guardan ambos como enteros; en el token llegan como texto.
        if not (_es_id(usuario.id) and _es_id(usuario.perfil_id)):
            raise AuthenticationFailed("Token inválido.")
        return resultado

    def authenticate_header(self, request) -> str:
        # Sin este método DRF responde 403, y contracts/jwt.md exige 401.
        return 'Bearer realm="api"'


def _es_id(valor) -> bool:
    return isinstance(valor, str) and valor.isascii() and valor.isdigit()
