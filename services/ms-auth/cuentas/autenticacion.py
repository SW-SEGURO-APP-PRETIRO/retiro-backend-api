from rest_framework.authentication import BaseAuthentication
from rest_framework.permissions import SAFE_METHODS, BasePermission

from cuentas import administracion, tokens
from cuentas.errores import SesionInvalida


class AccessVigente(BaseAuthentication):
    """Exige un access en `Authorization: Bearer`. `request.user` son sus claims."""

    def authenticate(self, request):
        cabecera = request.headers.get("Authorization", "")
        if not cabecera.startswith("Bearer "):
            raise SesionInvalida
        return tokens.leer(cabecera.removeprefix("Bearer ").strip(), "access"), None


class EsAdminSistema(BasePermission):
    """Consultar pide un access vigente; cambiar algo, además, `step_up`. Va antes de leer el cuerpo."""

    def has_permission(self, request, view) -> bool:
        administracion.autorizar(request.user, step_up=request.method not in SAFE_METHODS)
        return True
