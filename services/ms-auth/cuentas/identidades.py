"""Perfil, rol y plantel de una cuenta. Viven en `ms-identidades`, no en `db_auth`.

Si ese servicio no responde, todo falla cerrado: sin rol ni plantel no se emite ningún token.
"""
import logging
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

from django.conf import settings

from cuentas import internos
from cuentas.errores import FiltroDemasiadoAmplio, ServicioNoDisponible
from shared.jwt_plazos import ROLES_CERRADOS

ADMIN_SISTEMA = "ADMIN_SISTEMA"
ADMIN_ESCOLAR = "ADMIN_ESCOLAR"
ROLES_DE_PLANTEL = ROLES_CERRADOS - {ADMIN_SISTEMA}

# Lo más que entrega `ms-identidades` por página, y lo más que se junta para un filtro.
POR_PAGINA = 100
MAX_MEMBRESIAS = 5_000
MAX_ID = 2**63 - 1

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Contexto:
    perfil_id: int
    rol: str
    institucion_id: int | None


@dataclass(frozen=True)
class Membresia:
    usuario_id: int
    rol: str
    institucion_id: int
    activa: bool


class Identidades(Protocol):
    def contexto(self, usuario_id: int, *, es_admin_sistema: bool) -> Contexto | None:
        """`None` si la cuenta no tiene un rol activo. Si no hay respuesta, lanza un error."""

    def crear_perfil(self, *, usuario_id: int, institucion_id: int | None, rol: str, persona: dict) -> None:
        """Perfil y membresía; `ADMIN_SISTEMA` va sin plantel ni membresía. Lanza `Conflicto` si la cédula ya es de otra cuenta."""

    def eliminar_perfil(self, usuario_id: int) -> None:
        """Deshace `crear_perfil`. No falla si ya no existe."""

    def membresias(
        self, *, rol: str | None = None, institucion_id: int | None = None,
        usuario_ids: list[int] | None = None, solo_activas: bool = True,
    ) -> list[Membresia]:
        """Todas las que cumplen el filtro, o un error: nunca una lista incompleta."""

    def sustituir_administrador(
        self, *, institucion_id: int, anterior_usuario_id: int, nuevo_usuario_id: int, actor_id: int,
        ip_origen: str | None,
    ) -> None:
        """Activa al nuevo y da de baja al anterior a la vez. Repetirla lanza `Conflicto`."""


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

    def membresias(
        self, *, rol: str | None = None, institucion_id: int | None = None,
        usuario_ids: list[int] | None = None, solo_activas: bool = True,
    ) -> list[Membresia]:
        filtros = {
            "rol": rol,
            "institucion_id": institucion_id,
            "usuario_id": ",".join(map(str, usuario_ids)) if usuario_ids is not None else None,
            "estado": "ACTIVA" if solo_activas else None,
        }
        filtros = {campo: valor for campo, valor in filtros.items() if valor is not None}

        def pedida(m: Membresia) -> bool:
            return (
                rol in (None, m.rol)
                and institucion_id in (None, m.institucion_id)
                and (usuario_ids is None or m.usuario_id in usuario_ids)
                and (m.activa or not solo_activas)
            )

        juntas, total, pagina = [], None, 0
        while total is None or len(juntas) < total:
            pagina += 1
            consulta = urlencode({**filtros, "page": pagina, "page_size": POR_PAGINA})
            estado, datos = internos.pedir("GET", f"{self._url}membresias/?{consulta}")
            try:
                cuantas, filas = datos["count"], [_membresia(fila) for fila in datos["results"]]
            except (KeyError, TypeError) as exc:
                raise ServicioNoDisponible from exc
            if type(cuantas) is not int:
                raise ServicioNoDisponible
            if cuantas > MAX_MEMBRESIAS:
                raise FiltroDemasiadoAmplio
            # Si el total cambia entre dos páginas, alguna fila pudo quedar fuera. Y si llega una fila
            # que no se pidió, el filtro no se aplicó. En los dos casos es mejor no responder la lista.
            completa = filas or cuantas == 0
            if estado != 200 or total not in (None, cuantas) or not completa or not all(map(pedida, filas)):
                logger.error("Membresías incompletas o fuera del filtro. pagina=%s", pagina)
                raise ServicioNoDisponible
            total = cuantas
            juntas += filas
        return juntas

    def sustituir_administrador(self, **datos) -> None:
        estado, _ = internos.pedir("POST", f"{self._url}administradores/sustituir/", datos)
        if estado == 404:
            # El perfil del nuevo ya se comprobó: falta la ruta o alguien lo borró a la vez.
            raise ServicioNoDisponible


def _membresia(fila: dict) -> Membresia:
    """Lanza `KeyError` o `TypeError` si la fila no cumple el contrato de `ms-identidades`."""
    usuario_id, institucion_id = fila["usuario_id"], fila["institucion_id"]
    if not (_es_id(usuario_id) and _es_id(institucion_id) and max(usuario_id, institucion_id) <= MAX_ID):
        raise TypeError("id")
    if fila["rol"] not in ROLES_DE_PLANTEL or fila["estado"] not in ("ACTIVA", "INACTIVA"):
        raise TypeError("rol o estado")
    return Membresia(usuario_id, fila["rol"], institucion_id, fila["estado"] == "ACTIVA")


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

    def membresias(self, **filtros) -> list[Membresia]:
        raise ServicioNoDisponible

    def sustituir_administrador(self, **datos) -> None:
        raise ServicioNoDisponible


def identidades() -> Identidades:
    if not settings.MS_IDENTIDADES_URL:
        return IdentidadesSinConfigurar()
    return IdentidadesHttp(settings.MS_IDENTIDADES_URL)
