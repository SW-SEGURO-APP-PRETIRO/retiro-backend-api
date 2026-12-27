"""Perfil, rol y plantel de una cuenta. Viven en `ms-identidades`, no en `db_auth`.

Si ese servicio no responde, todo falla cerrado: sin rol ni plantel no se emite ningún token.
"""
import logging
from dataclasses import dataclass
from typing import Protocol

from django.conf import settings

from cuentas import internos
from cuentas.errores import ServicioNoDisponible
from shared.jwt_plazos import ROLES_CERRADOS

ADMIN_SISTEMA = "ADMIN_SISTEMA"
ROLES_DE_PLANTEL = ROLES_CERRADOS - {ADMIN_SISTEMA}

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Contexto:
    perfil_id: int
    rol: str
    institucion_id: int | None


class Identidades(Protocol):
    def contexto(self, usuario_id: int, *, es_admin_sistema: bool) -> Contexto | None:
        """`None` si la cuenta no tiene un rol activo. Si no hay respuesta, lanza un error."""

    def crear_perfil(self, *, usuario_id: int, institucion_id: int | None, rol: str, persona: dict) -> None:
        """Perfil y membresía; `ADMIN_SISTEMA` va sin plantel ni membresía. Lanza `Conflicto` si la cédula ya es de otra cuenta."""

    def eliminar_perfil(self, usuario_id: int) -> None:
        """Deshace `crear_perfil`. No falla si ya no existe."""


class IdentidadesHttp:
    def __init__(self, url: str):
        self._url = f"{url}/api/v1/identidades/internos/"

    def contexto(self, usuario_id: int, *, es_admin_sistema: bool) -> Contexto | None:
        estado, datos = internos.pedir("GET", f"{self._url}usuarios/{usuario_id}/contexto/")
        if estado == 404:
            return None
        try:
            perfil_id, membresias = datos["perfil_id"], datos["membresias"]
            # Al rol global no le afectan las membresías: si las contara, un administrador escolar
            # podría dejar fuera al del sistema agregándole una.
            if not es_admin_sistema and len(membresias) != 1:
                # Cada cuenta tiene un solo rol.
                logger.warning("La cuenta %s tiene %s membresías activas", usuario_id, len(membresias))
                return None
            rol, institucion_id = (
                (ADMIN_SISTEMA, None)
                if es_admin_sistema
                else (membresias[0]["rol"], membresias[0]["institucion_id"])
            )
        except (KeyError, TypeError) as exc:
            raise ServicioNoDisponible from exc
        # El rol global solo sale de `db_auth`: otro servicio no puede otorgarlo.
        plantel_valido = es_admin_sistema or (rol in ROLES_DE_PLANTEL and _es_id(institucion_id))
        if not (_es_id(perfil_id) and plantel_valido):
            raise ServicioNoDisponible
        return Contexto(perfil_id, rol, institucion_id)

    def crear_perfil(self, *, usuario_id: int, institucion_id: int | None, rol: str, persona: dict) -> None:
        cuerpo = {"usuario_id": usuario_id, "institucion_id": institucion_id, "rol": rol, **persona}
        estado, _ = internos.pedir("POST", f"{self._url}perfiles/", cuerpo)
        if estado == 404:
            raise ServicioNoDisponible

    def eliminar_perfil(self, usuario_id: int) -> None:
        internos.pedir("DELETE", f"{self._url}perfiles/{usuario_id}/")


def _es_id(valor) -> bool:
    # bool es subclase de int: True no es un id.
    return type(valor) is int and valor > 0


class IdentidadesSinConfigurar:
    def contexto(self, usuario_id: int, *, es_admin_sistema: bool) -> Contexto | None:
        raise ServicioNoDisponible

    def crear_perfil(self, **datos) -> None:
        raise ServicioNoDisponible

    def eliminar_perfil(self, usuario_id: int) -> None:
        raise ServicioNoDisponible


def identidades() -> Identidades:
    if not settings.MS_IDENTIDADES_URL:
        return IdentidadesSinConfigurar()
    return IdentidadesHttp(settings.MS_IDENTIDADES_URL)
