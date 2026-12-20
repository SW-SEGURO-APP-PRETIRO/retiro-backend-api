"""Permisos RBAC, bloqueo estricto a ADMIN_SISTEMA y validación cacheada de institución activa."""
import logging
import threading
import time

from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import BasePermission

from estudiantes.instituciones_client import InstitucionesServicioError, get_instituciones_client
from shared import jwt_auth
from shared.drf_jwt import (
    ROLES_VALIDOS,
    obtener_institucion_id_usuario,
    obtener_perfil_id,
    obtener_usuario_id,
)

logger = logging.getLogger(__name__)

_cache_lock = threading.Lock()
_institucion_activa_cache: dict[int, float] = {}

__all__ = [
    "ROLES_VALIDOS",
    "obtener_usuario_id",
    "obtener_institucion_id_usuario",
    "obtener_perfil_id",
    "ServicioInstitucionesNoDisponible",
    "limpiar_cache_institucion_activa",
    "invalidar_cache_institucion",
    "EsAdminEscolar",
    "EsAdminEscolarOPadre",
    "InstitucionActivaPermission",
]


def limpiar_cache_institucion_activa() -> None:
    with _cache_lock:
        _institucion_activa_cache.clear()


def invalidar_cache_institucion(institucion_id: int) -> None:
    with _cache_lock:
        _institucion_activa_cache.pop(institucion_id, None)


def _esta_en_cache_activa(institucion_id: int) -> bool:
    ahora = time.monotonic()
    with _cache_lock:
        expira_en = _institucion_activa_cache.get(institucion_id)
        if expira_en is None:
            return False
        if ahora < expira_en:
            return True
        _institucion_activa_cache.pop(institucion_id, None)
        return False


def _guardar_en_cache_activa(institucion_id: int, ttl_segundos: float) -> None:
    if ttl_segundos <= 0:
        return
    with _cache_lock:
        _institucion_activa_cache[institucion_id] = time.monotonic() + ttl_segundos


class ServicioInstitucionesNoDisponible(APIException):
    """Error 503 fail-closed cuando no se puede validar el estado institucional."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "service_unavailable"

    def __init__(self, detail: str = "No se pudo verificar el estado de la institución.") -> None:
        super().__init__(detail={"detalle": detail})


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
    """Rechaza llamadas si la institución está suspendida o inactiva (Redis + caché TTL corto + ms-instituciones)."""

    message = "La institución no se encuentra activa."

    def has_permission(self, request, view) -> bool:
        institucion_id = obtener_institucion_id_usuario(request.user)
        if institucion_id is None:
            return False

        redis_disponible = True
        try:
            if jwt_auth._redis.sismember("instituciones_suspendidas", str(institucion_id)):
                invalidar_cache_institucion(institucion_id)
                return False
        except Exception:  # noqa: BLE001
            redis_disponible = False
            logger.warning(
                "No se pudo consultar instituciones_suspendidas en Redis; validando contra ms-instituciones sin caché.",
                exc_info=True,
            )

        ttl = float(getattr(settings, "INSTITUCION_ACTIVA_CACHE_TTL_SECONDS", 30))
        if redis_disponible and ttl > 0 and _esta_en_cache_activa(institucion_id):
            return True

        try:
            activa = get_instituciones_client().institucion_esta_activa(
                institucion_id,
                auth_token=getattr(request, "auth", None),
            )
        except InstitucionesServicioError as exc:
            raise ServicioInstitucionesNoDisponible(str(exc)) from exc

        if activa:
            if redis_disponible and ttl > 0:
                _guardar_en_cache_activa(institucion_id, ttl)
        else:
            invalidar_cache_institucion(institucion_id)
        return activa
