"""Consultas a otros servicios. Todas fallan cerradas: sin una respuesta clara, no se emite.

- `ms-cuidadores`: si la autorización permite retirar (token interno) y quién la pidió (JWT).
- `ms-estudiantes`: estado, curso y hora especial del estudiante (JWT).
- `ms-instituciones`: zona horaria, holgura y hora de salida del curso (JWT).
"""
import json
import threading
from dataclasses import dataclass
from datetime import date, time, timedelta
from zoneinfo import ZoneInfo

import urllib3
from django.conf import settings


class ServicioNoDisponible(Exception):
    """Otro servicio no responde, responde algo inesperado o no está configurado."""


class SinAcceso(Exception):
    """El otro servicio respondió que quien pregunta no puede ver ese dato."""


@dataclass(frozen=True)
class Verificacion:
    autorizacion_id: int
    estudiante_id: int
    cuidador_id: int
    tipo: str
    es_titular: bool
    perfil_id: int | None
    fecha_inicio: date | None
    fecha_fin: date | None
    puede_retirar: bool
    motivo: str


@dataclass(frozen=True)
class Estudiante:
    curso_id: int
    hora_salida_especial: time | None
    activo: bool


@dataclass(frozen=True)
class Plantel:
    zona: ZoneInfo
    holgura: timedelta


class _Cliente:
    servicio = ""

    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url
        self._jwt = {"Authorization": f"Bearer {token}"}

    def _get(self, ruta: str, cabeceras: dict, campos: dict | None = None) -> dict | None:
        """El JSON de un 200, None si es 404. Un 403 es SinAcceso; lo demás, ServicioNoDisponible."""
        if not self._base_url:
            raise ServicioNoDisponible(f"La dirección de {self.servicio} no está configurada.")
        plazo = settings.DEPENDENCIAS_TIMEOUT_SECONDS
        try:
            respuesta = _pool().request(
                "GET",
                f"{self._base_url}{ruta}",
                fields=campos,
                headers={"Accept": "application/json", **cabeceras},
                timeout=urllib3.Timeout(connect=plazo, read=plazo),
                redirect=False,
            )
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            raise ServicioNoDisponible(f"{self.servicio} no responde.") from exc
        if respuesta.status == 404:
            return None
        if respuesta.status == 403:
            raise SinAcceso(f"{self.servicio} respondió HTTP 403.")
        if respuesta.status != 200:
            raise ServicioNoDisponible(f"{self.servicio} respondió HTTP {respuesta.status}.")
        try:
            datos = json.loads(respuesta.data.decode("utf-8"))
        except ValueError as exc:
            raise self._inesperada() from exc
        if not isinstance(datos, dict):
            raise self._inesperada()
        return datos

    def _inesperada(self) -> ServicioNoDisponible:
        return ServicioNoDisponible(f"{self.servicio} devolvió una respuesta inesperada.")


class Cuidadores(_Cliente):
    servicio = "ms-cuidadores"

    def verificar(self, *, institucion_id: int, autorizacion_id: int) -> Verificacion | None:
        """None si la autorización no existe en ese plantel."""
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/cuidadores/internos/autorizaciones/{autorizacion_id}/verificacion/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
                {"institucion_id": str(institucion_id)},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            return None
        try:
            if _id(datos["autorizacion_id"]) != autorizacion_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            tipo = datos["tipo"]
            if tipo not in ("FIJO", "TEMPORAL"):
                raise ValueError
            return Verificacion(
                autorizacion_id=autorizacion_id,
                estudiante_id=_id(datos["estudiante_id"]),
                cuidador_id=_id(datos["cuidador_id"]),
                tipo=tipo,
                es_titular=datos["es_titular"] is True,
                perfil_id=None if datos["perfil_id"] is None else _id(datos["perfil_id"]),
                # Un temporal siempre trae su rango; sin él no se sabe hasta cuándo vale.
                fecha_inicio=date.fromisoformat(datos["fecha_inicio"]) if tipo == "TEMPORAL" else None,
                fecha_fin=date.fromisoformat(datos["fecha_fin"]) if tipo == "TEMPORAL" else None,
                puede_retirar=datos["puede_retirar"] is True,
                motivo=str(datos["motivo"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def solicitada_por(self, autorizacion_id: int) -> int | None:
        """Perfil del padre que la pidió. None si el padre del token no la ve."""
        try:
            datos = self._get(f"/api/v1/cuidadores/autorizaciones/{autorizacion_id}/", self._jwt)
        except SinAcceso:
            return None
        if datos is None:
            return None
        try:
            return _id(datos["solicitada_por_perfil_id"])
        except (KeyError, ValueError) as exc:
            raise self._inesperada() from exc


class Estudiantes(_Cliente):
    servicio = "ms-estudiantes"

    def obtener(self, *, institucion_id: int, estudiante_id: int) -> Estudiante:
        """SinAcceso si quien pregunta no puede ver al estudiante o no existe en su plantel."""
        datos = self._get(f"/api/v1/estudiantes/{estudiante_id}/", self._jwt)
        if datos is None:
            raise SinAcceso("ms-estudiantes no encontró al estudiante.")
        try:
            if _id(datos["id"]) != estudiante_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            especial = datos["hora_salida_especial"]
            return Estudiante(
                curso_id=_id(datos["curso_id"]),
                hora_salida_especial=None if especial is None else _hora(especial),
                activo=datos["estado"] == "ACTIVO",
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc


class Instituciones(_Cliente):
    servicio = "ms-instituciones"

    def plantel(self, institucion_id: int) -> Plantel:
        """SinAcceso si el plantel está suspendido o no existe."""
        datos = self._get("/api/v1/instituciones/mi-institucion/", self._jwt)
        if datos is None:
            raise SinAcceso("ms-instituciones no encontró el plantel.")
        try:
            holgura = datos["holgura_minutos"]
            if _id(datos["id"]) != institucion_id or type(holgura) is not int or not 15 <= holgura <= 45:
                raise ValueError
            return Plantel(zona=ZoneInfo(datos["zona_horaria"]), holgura=timedelta(minutes=holgura))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise self._inesperada() from exc

    def hora_salida(self, *, institucion_id: int, curso_id: int) -> time:
        datos = self._get(f"/api/v1/instituciones/cursos/{curso_id}/", self._jwt)
        try:
            # Un curso que no existe o ya no está activo no da una hora en la que confiar.
            if datos is None or datos["activo"] is not True:
                raise ValueError
            if _id(datos["id"]) != curso_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            return _hora(datos["hora_salida"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ServicioNoDisponible(f"El curso {curso_id} no tiene una hora de salida utilizable.") from exc


@dataclass(frozen=True)
class Dependencias:
    cuidadores: Cuidadores
    estudiantes: Estudiantes
    instituciones: Instituciones


def conectar(token: str) -> Dependencias:
    """Los tres servicios, con el JWT de quien hace la petición."""
    return Dependencias(
        cuidadores=Cuidadores(settings.MS_CUIDADORES_URL, token),
        estudiantes=Estudiantes(settings.MS_ESTUDIANTES_URL, token),
        instituciones=Instituciones(settings.MS_INSTITUCIONES_URL, token),
    )


def _id(valor) -> int:
    # bool es subclase de int: True no es un id.
    if type(valor) is not int or valor < 1:
        raise ValueError("Id inválido.")
    return valor


def _hora(valor: str) -> time:
    hora = time.fromisoformat(valor)
    if hora.tzinfo is not None:
        raise ValueError("La hora de salida es local, sin zona.")
    return hora


_candado = threading.Lock()
_http = None


def _pool() -> urllib3.PoolManager:
    global _http
    with _candado:
        if _http is None:
            _http = urllib3.PoolManager(num_pools=4, maxsize=10, retries=False)
        return _http
