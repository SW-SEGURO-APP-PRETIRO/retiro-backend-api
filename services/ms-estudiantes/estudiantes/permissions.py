"""Permisos RBAC, bloqueo estricto a ADMIN_SISTEMA, verificación de institución activa y lectura segura de perfil_id."""
import logging

import jwt
from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import BasePermission

from estudiantes.instituciones_client import InstitucionesServicioError, get_instituciones_client
from shared import jwt_auth

logger = logging.getLogger(__name__)

ROLES_VALIDOS = frozenset(
    {
        "ADMIN_SISTEMA",
        "ADMIN_ESCOLAR",
        "PADRE",
        "GUARDIA",
        "CUIDADOR_FIJO",
    }
)


class ServicioInstitucionesNoDisponible(APIException):
    """Error 503 fail-closed cuando no se puede validar el estado institucional."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "service_unavailable"

    def __init__(self, detail: str = "No se pudo verificar el estado de la institución.") -> None:
        super().__init__(detail={"detalle": detail})


def _entero_positivo(valor) -> int | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        return None
    return numero if numero > 0 else None


def obtener_usuario_id(user) -> int | None:
    return _entero_positivo(getattr(user, "id", None))


def obtener_institucion_id_usuario(user) -> int | None:
    return _entero_positivo(getattr(user, "institucion_id", None))


def obtener_perfil_id(request) -> int | None:
    """Obtiene perfil_id desde request.user o desde el JWT verificado en request.auth."""
    directo = _entero_positivo(getattr(request.user, "perfil_id", None))
    if directo is not None:
        return directo

    token = getattr(request, "auth", None)
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        claims = jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    except jwt.InvalidTokenError:
        return None
    return _entero_positivo(claims.get("perfil_id"))


class EsAdminEscolar(BasePermission):
    message = "Esta acción requiere el rol ADMIN_ESCOLAR vinculado a una institución."

    def has_permission(self, request, view) -> bool:
        return (
            getattr(request.user, "rol", None) == "ADMIN_ESCOLAR"
            and obtener_institucion_id_usuario(request.user) is not None
        )


class EsAdminEscolarOPadre(BasePermission):
    message = "Solo ADMIN_ESCOLAR o PADRE pueden acceder a los datos estudiantiles."

    def has_permission(self, request, view) -> bool:
        rol = getattr(request.user, "rol", None)
        if rol not in ROLES_VALIDOS:
            return False
        if obtener_institucion_id_usuario(request.user) is None:
            return False
        if rol == "ADMIN_ESCOLAR":
            return True
        if rol == "PADRE":
            return obtener_perfil_id(request) is not None
        return False


class InstitucionActivaPermission(BasePermission):
    """Rechaza llamadas si la institución está suspendida o inactiva (Redis + ms-instituciones)."""

    message = "La institución no se encuentra activa."

    def has_permission(self, request, view) -> bool:
        institucion_id = obtener_institucion_id_usuario(request.user)
        if institucion_id is None:
            return False
        try:
            if jwt_auth._redis.sismember("instituciones_suspendidas", str(institucion_id)):
                return False
        except Exception:  # noqa: BLE001
            logger.warning(
                "No se pudo consultar instituciones_suspendidas en Redis; validando contra ms-instituciones.",
                exc_info=True,
            )

        try:
            return get_instituciones_client().institucion_esta_activa(
                institucion_id,
                auth_token=getattr(request, "auth", None),
            )
        except InstitucionesServicioError as exc:
            raise ServicioInstitucionesNoDisponible(str(exc)) from exc
