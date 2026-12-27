"""Adaptadores hacia otros servicios. Todos fallan cerrados: si no hay respuesta, no se concede.

- Vínculos: `ms-estudiantes`, con el JWT del padre (contrato acordado en el PR #60).
- Almacén de fotos: MinIO llega con BE-5.2.
- Cuentas del fijo: `ms-identidades` (`POST cuidadores-fijos/`), con el JWT del administrador que aprueba.
  `ms-identidades` crea la cuenta en `ms-auth` y envía la clave temporal.
"""
import json
import threading

import urllib3
from django.conf import settings

RUTA_VINCULOS = "/api/v1/estudiantes/relaciones-padre-estudiante/"
RUTA_CUENTA_FIJO = "/api/v1/identidades/cuidadores-fijos/"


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


class CuentaRechazada(Exception):
    """`ms-identidades` no crea la cuenta con esos datos (400 o 409): reintentar no la crearía."""


class CuentasHttp:
    """Pide a `ms-identidades` la cuenta del fijo con el JWT del administrador que lo aprueba.

    El plantel sale de ese token. 201 y 200 (la misma alta repetida) devuelven el `perfil_id`.
    """

    def __init__(self, base_url: str, token: str, *, timeout: float, http=None) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self._http = http or _pool()

    def crear_cuenta_fijo(self, *, institucion_id: int, cedula: str, nombres: str, apellidos: str, correo: str) -> int:
        try:
            respuesta = self._http.request(
                "POST",
                f"{self._base_url}{RUTA_CUENTA_FIJO}",
                body=json.dumps(
                    {"correo": correo, "cedula": cedula, "nombres": nombres, "apellidos": apellidos}
                ).encode("utf-8"),
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._token}",
                },
                timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
                redirect=False,
            )
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            raise ServicioNoDisponible("No se pudo contactar a ms-identidades.") from exc
        if respuesta.status in (400, 409):
            raise CuentaRechazada(f"ms-identidades rechazó la cuenta del fijo (HTTP {respuesta.status}).")
        if respuesta.status not in (200, 201):
            raise ServicioNoDisponible(f"ms-identidades respondió HTTP {respuesta.status}.")
        try:
            datos = json.loads(respuesta.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServicioNoDisponible("ms-identidades devolvió una respuesta inválida.") from exc
        if not (
            isinstance(datos, dict)
            and datos.get("rol") == "CUIDADOR_FIJO"
            and _mismo(datos.get("institucion_id"), institucion_id)
        ):
            raise ServicioNoDisponible("ms-identidades devolvió una respuesta inesperada.")
        # `activar_fijo` comprueba que sea un entero positivo.
        return datos.get("perfil_id")


class CuentasSinConfigurar:
    def crear_cuenta_fijo(self, **datos) -> int:
        raise ServicioNoDisponible("La creación de cuentas (MS_IDENTIDADES_URL) no está configurada.")


def vinculos(token: str):
    """Vínculos con el JWT de quien hace la petición."""
    if not settings.MS_ESTUDIANTES_URL:
        return VinculosSinConfigurar()
    return VinculosHttp(settings.MS_ESTUDIANTES_URL, token, timeout=settings.MS_ESTUDIANTES_TIMEOUT_SECONDS)


def almacen():
    return AlmacenSinConfigurar()


def cuentas(token: str):
    """Cuentas con el JWT del administrador que aprueba."""
    if not settings.MS_IDENTIDADES_URL:
        return CuentasSinConfigurar()
    return CuentasHttp(settings.MS_IDENTIDADES_URL, token, timeout=settings.MS_IDENTIDADES_TIMEOUT_SECONDS)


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
