"""Perfil, rol y plantel de una cuenta. Viven en `ms-identidades`, no en `db_auth`.

Las rutas internas que se llaman aquí están pedidas en BE-1.4 y todavía no existen. Mientras
tanto todo falla cerrado: sin rol ni plantel no se emite ningún token.
"""
import json
import logging
from dataclasses import dataclass
from typing import Protocol

import urllib3
from django.conf import settings

from cuentas.errores import Conflicto, ServicioNoDisponible
from shared.jwt_plazos import ROLES_CERRADOS

ADMIN_SISTEMA = "ADMIN_SISTEMA"
ROLES_DE_PLANTEL = ROLES_CERRADOS - {ADMIN_SISTEMA}

logger = logging.getLogger(__name__)

# Menor que los 5 s que espera `ms-instituciones`: así recibe el error y no un corte.
_http = urllib3.PoolManager(maxsize=10, retries=False, timeout=urllib3.Timeout(connect=1, read=2.5))


@dataclass(frozen=True)
class Contexto:
    perfil_id: int
    rol: str
    institucion_id: int | None
    institucion_nombre: str = ""


class Identidades(Protocol):
    def contexto(self, usuario_id: int, *, es_admin_sistema: bool) -> Contexto | None:
        """`None` si la cuenta no tiene un rol activo. Si no hay respuesta, lanza un error."""

    def crear_perfil(self, *, usuario_id: int, institucion_id: int | None, rol: str, persona: dict) -> None:
        """Perfil y membresía; `ADMIN_SISTEMA` va sin plantel ni membresía. Lanza `Conflicto` si la cédula ya es de otra cuenta."""

    def eliminar_perfil(self, usuario_id: int) -> None:
        """Deshace `crear_perfil`. No falla si ya no existe."""


class IdentidadesHttp:
    def __init__(self, url: str, token: str):
        self._url = f"{url}/api/v1/identidades/internos/"
        self._cabeceras = {"X-Internal-Service-Token": token, "Content-Type": "application/json"}

    def contexto(self, usuario_id: int, *, es_admin_sistema: bool) -> Contexto | None:
        estado, datos = self._pedir("GET", f"usuarios/{usuario_id}/contexto/")
        if estado == 404:
            return None
        try:
            perfil_id, membresias = datos["perfil_id"], datos["membresias"]
            if len(membresias) != (0 if es_admin_sistema else 1):
                # Cada cuenta tiene un solo rol: el global o el de una membresía.
                logger.warning("La cuenta %s tiene %s membresías activas", usuario_id, len(membresias))
                return None
            if es_admin_sistema:
                return Contexto(perfil_id, ADMIN_SISTEMA, None)
            rol, institucion_id = membresias[0]["rol"], membresias[0]["institucion_id"]
        except (KeyError, TypeError) as exc:
            raise ServicioNoDisponible from exc
        if rol not in ROLES_DE_PLANTEL or type(institucion_id) is not int:
            # El rol global solo sale de `db_auth`: otro servicio no puede otorgarlo.
            raise ServicioNoDisponible
        return Contexto(perfil_id, rol, institucion_id)

    def crear_perfil(self, *, usuario_id: int, institucion_id: int | None, rol: str, persona: dict) -> None:
        cuerpo = {"usuario_id": usuario_id, "institucion_id": institucion_id, "rol": rol, **persona}
        estado, _ = self._pedir("POST", "perfiles/", cuerpo)
        if estado == 404:
            raise ServicioNoDisponible

    def eliminar_perfil(self, usuario_id: int) -> None:
        self._pedir("DELETE", f"perfiles/{usuario_id}/")

    def _pedir(self, metodo: str, ruta: str, cuerpo: dict | None = None) -> tuple[int, dict]:
        """Devuelve 2xx o 404. Un 409 es `Conflicto`; lo demás, `ServicioNoDisponible`."""
        try:
            r = _http.request(
                metodo, self._url + ruta, headers=self._cabeceras, body=json.dumps(cuerpo) if cuerpo else None
            )
            datos = json.loads(r.data) if r.data and 200 <= r.status < 300 else {}
        except (urllib3.exceptions.HTTPError, ValueError) as exc:
            raise ServicioNoDisponible from exc
        if r.status == 409:
            raise Conflicto
        if r.status != 404 and not 200 <= r.status < 300:
            raise ServicioNoDisponible
        return r.status, datos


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
    return IdentidadesHttp(settings.MS_IDENTIDADES_URL, settings.INTERNAL_SERVICE_TOKEN)
