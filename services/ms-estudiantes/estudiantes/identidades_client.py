"""Cliente fail-closed y reutilizable hacia ms-identidades para validar perfiles PADRE de la institución.

Nota de integración: el contrato definitivo del endpoint de consulta de perfil/membresía
se alineará cuando `ms-identidades` (PR #58 / BE-1.8) salga de borrador.
"""
import json
import threading
from typing import Protocol

import urllib3
from django.conf import settings


class IdentidadesServicioError(RuntimeError):
    """Se lanza cuando ms-identidades no responde o no está configurado."""


class PadrePerfilInvalidoError(ValueError):
    """Se lanza cuando un padre_perfil_id no existe o no es un PADRE activo de la institución."""


class IdentidadesClientPort(Protocol):
    def padre_pertenece_a_institucion(
        self,
        institucion_id: int,
        padre_perfil_id: int,
        *,
        auth_token: str | None = None,
    ) -> bool: ...


class IdentidadesNoDisponibleClient:
    """Implementación fail-closed cuando MS_IDENTIDADES_URL no está configurado."""

    def padre_pertenece_a_institucion(
        self,
        institucion_id: int,
        padre_perfil_id: int,
        *,
        auth_token: str | None = None,
    ) -> bool:
        raise IdentidadesServicioError(
            "El cliente de ms-identidades (MS_IDENTIDADES_URL) no está configurado."
        )


class HttpIdentidadesClient:
    """Adaptador HTTP con pool urllib3 reutilizable hacia ms-identidades."""

    def __init__(self, base_url: str, *, timeout: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._http = urllib3.PoolManager(num_pools=4, maxsize=10, retries=False)

    def _get_json(self, path: str, *, auth_token: str | None) -> tuple[int, dict | None]:
        headers = {"Accept": "application/json"}
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        try:
            resp = self._http.request(
                "GET",
                f"{self._base_url}{path}",
                headers=headers,
                timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
            )
            status_code = resp.status
            if status_code in (403, 404):
                return status_code, None
            if not (200 <= status_code < 300):
                raise IdentidadesServicioError(
                    f"ms-identidades respondió HTTP {status_code}."
                )
            raw = resp.data.decode("utf-8") or "{}"
        except IdentidadesServicioError:
            raise
        except (urllib3.exceptions.HTTPError, TimeoutError, OSError) as exc:
            raise IdentidadesServicioError("No se pudo consultar ms-identidades.") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise IdentidadesServicioError("Respuesta JSON inválida de ms-identidades.") from exc
        if not isinstance(data, dict):
            raise IdentidadesServicioError("Formato inesperado de respuesta de ms-identidades.")
        return status_code, data

    def padre_pertenece_a_institucion(
        self,
        institucion_id: int,
        padre_perfil_id: int,
        *,
        auth_token: str | None = None,
    ) -> bool:
        status_code, data = self._get_json(
            f"/api/v1/identidades/perfiles/{padre_perfil_id}/",
            auth_token=auth_token,
        )
        if status_code in (403, 404) or data is None:
            return False
        membresia = data.get("membresia") if isinstance(data.get("membresia"), dict) else data
        return (
            data.get("id") == padre_perfil_id
            and membresia.get("institucion_id") == institucion_id
            and membresia.get("rol") == "PADRE"
            and membresia.get("estado") == "ACTIVA"
        )


_client_lock = threading.Lock()
_identidades_client: IdentidadesClientPort | None = None
_http_client_cache: tuple[tuple[str, float], HttpIdentidadesClient] | None = None


def get_identidades_client() -> IdentidadesClientPort:
    global _http_client_cache
    if _identidades_client is not None:
        return _identidades_client
    base_url = getattr(settings, "MS_IDENTIDADES_URL", "").strip().rstrip("/")
    if base_url:
        timeout = float(getattr(settings, "MS_IDENTIDADES_TIMEOUT_SECONDS", 5.0))
        clave = (base_url, timeout)
        with _client_lock:
            if _http_client_cache is None or _http_client_cache[0] != clave:
                _http_client_cache = (clave, HttpIdentidadesClient(base_url, timeout=timeout))
            return _http_client_cache[1]
    return IdentidadesNoDisponibleClient()


def set_identidades_client(client: IdentidadesClientPort | None) -> None:
    global _identidades_client, _http_client_cache
    with _client_lock:
        _identidades_client = client
        if client is None:
            _http_client_cache = None
