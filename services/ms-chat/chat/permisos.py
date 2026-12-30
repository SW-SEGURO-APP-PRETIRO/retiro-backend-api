"""Quién usa el chat: `ADMIN_ESCOLAR` y `PADRE`. Los demás roles quedan fuera de todas las rutas."""
from dataclasses import dataclass

from rest_framework.permissions import BasePermission

from shared.drf_jwt import obtener_institucion_id_usuario, obtener_usuario_id

ROLES_CHAT = frozenset({"ADMIN_ESCOLAR", "PADRE"})


@dataclass(frozen=True)
class Persona:
    """La cuenta y su plantel, tomados del JWT ya validado. Nunca del cuerpo de la petición."""

    usuario_id: int
    institucion_id: int


def persona_de(usuario) -> Persona | None:
    """None si el rol no usa el chat o el token no trae ids utilizables."""
    if getattr(usuario, "rol", None) not in ROLES_CHAT:
        return None
    usuario_id, institucion_id = obtener_usuario_id(usuario), obtener_institucion_id_usuario(usuario)
    if usuario_id is None or institucion_id is None:
        return None
    return Persona(usuario_id=usuario_id, institucion_id=institucion_id)


class ParticipaDelChat(BasePermission):
    message = "Su rol no tiene acceso al chat."

    def has_permission(self, request, view) -> bool:
        return persona_de(request.user) is not None
