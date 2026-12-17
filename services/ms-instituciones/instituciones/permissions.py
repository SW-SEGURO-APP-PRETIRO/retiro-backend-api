"""Permisos RBAC y extracción segura de claims JWT para ms-instituciones."""
from rest_framework.permissions import BasePermission

from instituciones.models import Institucion

ROLES_VALIDOS = frozenset(
    {
        "ADMIN_SISTEMA",
        "ADMIN_ESCOLAR",
        "PADRE",
        "GUARDIA",
        "CUIDADOR_FIJO",
    }
)
ROLES_INSTITUCIONALES = frozenset({"ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"})


def obtener_usuario_id(user) -> int | None:
    raw = getattr(user, "id", None)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        valor = int(raw)
    except (TypeError, ValueError):
        return None
    return valor if valor > 0 else None


def obtener_institucion_id_usuario(user) -> int | None:
    raw = getattr(user, "institucion_id", None)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        valor = int(raw)
    except (TypeError, ValueError):
        return None
    return valor if valor > 0 else None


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
