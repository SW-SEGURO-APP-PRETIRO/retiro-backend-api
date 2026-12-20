"""Permisos RBAC para ms-instituciones (helpers de claims importados de shared.drf_jwt)."""
from rest_framework.permissions import BasePermission

from instituciones.models import Institucion
from shared.drf_jwt import (
    ROLES_INSTITUCIONALES,
    ROLES_VALIDOS,
    obtener_institucion_id_usuario,
    obtener_usuario_id,
)

__all__ = [
    "ROLES_INSTITUCIONALES",
    "ROLES_VALIDOS",
    "obtener_institucion_id_usuario",
    "obtener_usuario_id",
    "RolValidoPermission",
    "EsAdminSistema",
    "EsAdminEscolar",
    "EsMiembroInstitucion",
    "EsInstitucionActiva",
]


class RolValidoPermission(BasePermission):
    """Rechaza tokens cuyo rol esté fuera de la lista cerrada (RS-18)."""

    message = "Rol fuera de la lista autorizada."

    def has_permission(self, request, view) -> bool:
        return getattr(request.user, "rol", None) in ROLES_VALIDOS


class EsAdminSistema(BasePermission):
    message = "Esta acción requiere el rol ADMIN_SISTEMA."

    def has_permission(self, request, view) -> bool:
        return getattr(request.user, "rol", None) == "ADMIN_SISTEMA"


class EsAdminEscolar(BasePermission):
    message = "Esta acción requiere el rol ADMIN_ESCOLAR vinculado a una institución."

    def has_permission(self, request, view) -> bool:
        return (
            getattr(request.user, "rol", None) == "ADMIN_ESCOLAR"
            and obtener_institucion_id_usuario(request.user) is not None
        )


class EsMiembroInstitucion(BasePermission):
    message = "Esta consulta requiere pertenecer a una institución escolar."

    def has_permission(self, request, view) -> bool:
        return (
            getattr(request.user, "rol", None) in ROLES_INSTITUCIONALES
            and obtener_institucion_id_usuario(request.user) is not None
        )


class EsInstitucionActiva(BasePermission):
    """Rechaza llamadas escolares si la institución no está en estado ACTIVA."""

    message = "La institución no se encuentra activa."

    def has_permission(self, request, view) -> bool:
        institucion_id = obtener_institucion_id_usuario(request.user)
        if institucion_id is None:
            return False
        return Institucion.objects.filter(
            pk=institucion_id,
            estado=Institucion.Estado.ACTIVA,
        ).exists()
