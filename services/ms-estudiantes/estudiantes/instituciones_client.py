"""Cliente fail-closed hacia ms-instituciones para validar estado institucional y pertenencia de cursos."""
import json
from typing import Protocol
import urllib.error
import urllib.request

from django.conf import settings


class InstitucionesServicioError(RuntimeError):
    """Se lanza cuando ms-instituciones no responde o no está configurado."""


class CursoInvalidoError(ValueError):
    """Se lanza cuando un curso_id no existe dentro de la institución del actor."""


class InstitucionesClientPort(Protocol):
    def institucion_esta_activa(self, institucion_id: int, *, auth_token: str | None = None) -> bool: ...

    def curso_pertenece_a_institucion(
        self, institucion_id: int, curso_id: int, *, auth_token: str | None = None
    ) -> bool: ...


class InstitucionesNoDisponibleClient:
    """Implementación fail-closed cuando MS_INSTITUCIONES_URL no está configurado."""

    def institucion_esta_activa(self, institucion_id: int, *, auth_token: str | None = None) -> bool:
        raise InstitucionesServicioError(
            "El cliente de ms-instituciones (MS_INSTITUCIONES_URL) no está configurado."
        )

    def curso_pertenece_a_institucion(
        self, institucion_id: int, curso_id: int, *, auth_token: str | None = None
    ) -> bool:
        raise InstitucionesServicioError(
            "El cliente de ms-instituciones (MS_INSTITUCIONES_URL) no está configurado."
        )


class HttpInstitucionesClient:
    """Adaptador HTTP hacia ms-instituciones usando el Bearer JWT del actor."""

    def __init__(self, base_url: str, *, timeout: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def _get_json(self, path: str, *, auth_token: str | None) -> tuple[int, dict | None]:
        headers = {"Accept": "application/json"}
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        req = urllib.request.Request(f"{self._base_url}{path}", headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                status_code = resp.status
                raw = resp.read().decode("utf-8") or "{}"
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 404):
                return exc.code, None
            raise InstitucionesServicioError(
                f"ms-instituciones respondió HTTP {exc.code}."
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise InstitucionesServicioError("No se pudo consultar ms-instituciones.") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InstitucionesServicioError("Respuesta JSON inválida de ms-instituciones.") from exc
        if not isinstance(data, dict):
            raise InstitucionesServicioError("Formato inesperado de respuesta de ms-instituciones.")
        return status_code, data

    def institucion_esta_activa(self, institucion_id: int, *, auth_token: str | None = None) -> bool:
        status_code, data = self._get_json(
            "/api/v1/instituciones/mi-institucion/",
            auth_token=auth_token,
        )
        if status_code in (403, 404) or data is None:
            return False
        return data.get("id") == institucion_id and data.get("estado") == "ACTIVA"

    def curso_pertenece_a_institucion(
        self, institucion_id: int, curso_id: int, *, auth_token: str | None = None
    ) -> bool:
        status_code, data = self._get_json(
            f"/api/v1/instituciones/cursos/{curso_id}/",
            auth_token=auth_token,
        )
        if status_code in (403, 404) or data is None:
            return False
        return data.get("id") == curso_id and data.get("institucion_id") == institucion_id


_instituciones_client: InstitucionesClientPort | None = None


def get_instituciones_client() -> InstitucionesClientPort:
    if _instituciones_client is not None:
        return _instituciones_client
    base_url = getattr(settings, "MS_INSTITUCIONES_URL", "").strip().rstrip("/")
    if base_url:
        return HttpInstitucionesClient(
            base_url,
            timeout=float(getattr(settings, "MS_INSTITUCIONES_TIMEOUT_SECONDS", 5.0)),
        )
    return InstitucionesNoDisponibleClient()


def set_instituciones_client(client: InstitucionesClientPort | None) -> None:
    global _instituciones_client
    _instituciones_client = client
