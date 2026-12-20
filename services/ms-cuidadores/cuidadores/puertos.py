"""Adaptadores hacia otros servicios. Todos fallan cerrados: si no hay respuesta, no se concede.

- Vínculos: `ms-estudiantes`, con el JWT del padre (contrato acordado en el PR #60).
- Almacén de fotos: MinIO llega con BE-5.2.
- Cuentas del fijo: `ms-auth` y `ms-identidades` se conectan después.
"""
import json
import threading

import urllib3
from django.conf import settings

RUTA_VINCULOS = "/api/v1/estudiantes/relaciones-padre-estudiante/"


class ServicioNoDisponible(Exception):
    """Otro servicio no responde, responde con error o no está configurado."""


class VinculosHttp:
    """Pregunta a `ms-estudiantes` si el padre del token representa hoy al estudiante."""

    def __init__(self, base_url: str, token: str, *, timeout: float, http=None) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self._http = http or _pool()

    def es_representante(self, *, institucion_id: int, perfil_id: int, estudiante_id: int) -> bool:
        try:
            respuesta = self._http.request(
                "GET",
                f"{self._base_url}{RUTA_VINCULOS}",
                fields={"estudiante_id": str(estudiante_id)},
                headers={"Accept": "application/json", "Authorization": f"Bearer {self._token}"},
                timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
                redirect=False,
            )
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            raise ServicioNoDisponible("No se pudo consultar ms-estudiantes.") from exc
        # 401, 403 (plantel suspendido), 5xx o cualquier otra respuesta: no se concede.
        if respuesta.status != 200:
            raise ServicioNoDisponible(f"ms-estudiantes respondió HTTP {respuesta.status}.")
        try:
            vinculos = json.loads(respuesta.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServicioNoDisponible("ms-estudiantes devolvió una respuesta inválida.") from exc
        if not isinstance(vinculos, list):
            raise ServicioNoDisponible("ms-estudiantes devolvió una respuesta inesperada.")
        # ms-estudiantes ya filtra por el token; se comprueba igual cada campo.
        return any(
            isinstance(vinculo, dict)
            and vinculo.get("vigente") is True
            and _mismo(vinculo.get("institucion_id"), institucion_id)
            and _mismo(vinculo.get("padre_perfil_id"), perfil_id)
            and _mismo(vinculo.get("estudiante_id"), estudiante_id)
            for vinculo in vinculos
        )


class VinculosSinConfigurar:
    def es_representante(self, **datos) -> bool:
        raise ServicioNoDisponible("La consulta a ms-estudiantes (MS_ESTUDIANTES_URL) no está configurada.")


class AlmacenSinConfigurar:
    def guardar(self, key: str, data: bytes) -> None:
        raise ServicioNoDisponible("El almacén de fotos todavía no está configurado (BE-5.2).")

    def eliminar(self, key: str) -> None:
        raise ServicioNoDisponible("El almacén de fotos todavía no está configurado (BE-5.2).")


class CuentasSinConfigurar:
    def crear_cuenta_fijo(self, **datos) -> int:
        raise ServicioNoDisponible("La creación de cuentas (ms-auth, ms-identidades) todavía no está conectada.")


def vinculos(token: str):
    """Vínculos con el JWT de quien hace la petición."""
    if not settings.MS_ESTUDIANTES_URL:
        return VinculosSinConfigurar()
    return VinculosHttp(settings.MS_ESTUDIANTES_URL, token, timeout=settings.MS_ESTUDIANTES_TIMEOUT_SECONDS)


def almacen():
    return AlmacenSinConfigurar()


def cuentas():
    return CuentasSinConfigurar()


def _mismo(valor, esperado: int) -> bool:
    # bool es subclase de int: True no es un id.
    return type(valor) is int and valor == int(esperado)


_candado = threading.Lock()
_http = None


def _pool() -> urllib3.PoolManager:
    global _http
    with _candado:
        if _http is None:
            _http = urllib3.PoolManager(num_pools=4, maxsize=10, retries=False)
        return _http
