"""Cliente fail-closed y reutilizable hacia ms-cuidadores para crear el pase del padre titular (#28).

Al quedar vigente un vínculo padre-estudiante en `ms-estudiantes`, se invoca
`POST /api/v1/cuidadores/internos/titulares/` con `X-Internal-Service-Token` y
`{institucion_id, estudiante_id, perfil_id}`. La cédula y los nombres los consulta
`ms-cuidadores` directamente en `ms-identidades`.
"""
import json
import logging
import threading
from typing import Protocol

import urllib3
from django.conf import settings

logger = logging.getLogger(__name__)

RUTA_TITULARES = "/api/v1/cuidadores/internos/titulares/"


class CuidadoresServicioError(RuntimeError):
    """Se lanza cuando ms-cuidadores no responde, no está configurado o devuelve una respuesta inválida."""


class TitularConflictoError(ValueError):
    """Se lanza cuando ms-cuidadores rechaza crear el titular con 409 (padre bloqueado o no activo)."""


class CuidadoresClientPort(Protocol):
    def autorizar_titular(
        self,
        *,
        institucion_id: int,
        estudiante_id: int,
        perfil_id: int,
    ) -> dict: ...


class CuidadoresNoDisponibleClient:
    """Implementación fail-closed cuando MS_CUIDADORES_URL o INTERNAL_SERVICE_TOKEN no están configurados."""

    def autorizar_titular(
        self,
        *,
        institucion_id: int,
        estudiante_id: int,
        perfil_id: int,
    ) -> dict:
        raise CuidadoresServicioError(
            "El cliente de ms-cuidadores (MS_CUIDADORES_URL / INTERNAL_SERVICE_TOKEN) no está configurado."
        )


class HttpCuidadoresClient:
    """Adaptador HTTP con pool urllib3 reutilizable hacia ms-cuidadores."""

    def __init__(
        self,
        base_url: str,
        internal_token: str,
        *,
        timeout: float = 10.0,
        http=None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._timeout = timeout
        self._http = http or urllib3.PoolManager(num_pools=4, maxsize=10, retries=False)

    def autorizar_titular(
        self,
        *,
        institucion_id: int,
        estudiante_id: int,
        perfil_id: int,
    ) -> dict:
        payload = json.dumps(
            {
                "institucion_id": int(institucion_id),
                "estudiante_id": int(estudiante_id),
                "perfil_id": int(perfil_id),
            }
        ).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Internal-Service-Token": self._internal_token,
        }
        try:
            resp = self._http.request(
                "POST",
                f"{self._base_url}{RUTA_TITULARES}",
                body=payload,
                headers=headers,
                timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
                redirect=False,
            )
        except (urllib3.exceptions.HTTPError, TimeoutError, OSError) as exc:
            logger.error("No se pudo contactar a ms-cuidadores: %s", type(exc).__name__)
            raise CuidadoresServicioError("No se pudo contactar a ms-cuidadores.") from exc

        status_code = resp.status
        if status_code == 409:
            detalle = _extraer_detalle(resp.data) or (
                "No se pudo autorizar al padre titular en ms-cuidadores (bloqueado o no activo en el plantel)."
            )
            raise TitularConflictoError(detalle)
        if status_code not in (200, 201):
            logger.error("ms-cuidadores respondió HTTP %s al crear el pase titular.", status_code)
            raise CuidadoresServicioError(f"ms-cuidadores respondió HTTP {status_code}.")

        try:
            raw = resp.data.decode("utf-8") or "{}"
            data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CuidadoresServicioError("Respuesta JSON inválida de ms-cuidadores.") from exc
        if not isinstance(data, dict):
            raise CuidadoresServicioError("Formato inesperado de respuesta de ms-cuidadores.")
        return data


def _extraer_detalle(raw_body: bytes) -> str | None:
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        detalle = data.get("detalle")
        if isinstance(detalle, str) and detalle.strip():
            return detalle.strip()
    return None


_client_lock = threading.Lock()
_cuidadores_client: CuidadoresClientPort | None = None
_http_client_cache: tuple[tuple[str, str, float], HttpCuidadoresClient] | None = None


def get_cuidadores_client() -> CuidadoresClientPort:
    global _http_client_cache
    if _cuidadores_client is not None:
        return _cuidadores_client
    base_url = getattr(settings, "MS_CUIDADORES_URL", "").strip().rstrip("/")
    internal_token = getattr(settings, "INTERNAL_SERVICE_TOKEN", "").strip()
    if base_url and internal_token:
        timeout = float(getattr(settings, "MS_CUIDADORES_TIMEOUT_SECONDS", 10.0))
        clave = (base_url, internal_token, timeout)
        with _client_lock:
            if _http_client_cache is None or _http_client_cache[0] != clave:
                _http_client_cache = (
                    clave,
                    HttpCuidadoresClient(base_url, internal_token, timeout=timeout),
                )
            return _http_client_cache[1]
    return CuidadoresNoDisponibleClient()


def set_cuidadores_client(client: CuidadoresClientPort | None) -> None:
    global _cuidadores_client, _http_client_cache
    with _client_lock:
        _cuidadores_client = client
        if client is None:
            _http_client_cache = None
