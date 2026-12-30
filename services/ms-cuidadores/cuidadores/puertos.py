"""Adaptadores hacia otros servicios. Todos fallan cerrados: si no hay respuesta, no se concede.

- Vínculos: `ms-estudiantes`, con el JWT del padre (contrato acordado en el PR #60).
- Almacén de fotos: MinIO/S3 (`MINIO_*`), el mismo bucket que usa `ms-identidades`.
- Datos del padre titular: `ms-identidades` (`internos/padres/<perfil_id>/`), con `X-Internal-Service-Token`.
- Cuentas del fijo: `ms-identidades` (`POST cuidadores-fijos/`), con el JWT del administrador que aprueba.
  `ms-identidades` crea la cuenta en `ms-auth` y envía la clave temporal.
"""
import json
import logging
import threading

import urllib3
from django.conf import settings

logger = logging.getLogger(__name__)

RUTA_VINCULOS = "/api/v1/estudiantes/relaciones-padre-estudiante/"
RUTA_CUENTA_FIJO = "/api/v1/identidades/cuidadores-fijos/"
RUTA_PADRE = "/api/v1/identidades/internos/padres/{perfil_id}/"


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


class AlmacenS3:
    """Fotos cifradas del documento del cuidador en MinIO. La base solo guarda la clave del objeto."""

    def __init__(self, *, cliente=None) -> None:
        from botocore.exceptions import BotoCoreError, ClientError

        self._errores = (BotoCoreError, ClientError)
        self._bucket = settings.MINIO_BUCKET_DOCUMENTOS
        self._cliente = cliente or _cliente_s3()

    def guardar(self, key: str, data: bytes) -> None:
        try:
            self._cliente.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType="application/octet-stream")
        except self._errores as exc:
            # Sin el texto del error: puede citar la clave del objeto.
            logger.error("No se pudo guardar la foto en MinIO: %s", type(exc).__name__)
            raise ServicioNoDisponible("No se pudo guardar la foto del documento.") from exc

    def obtener(self, key: str) -> bytes:
        try:
            respuesta = self._cliente.get_object(Bucket=self._bucket, Key=key)
            return respuesta["Body"].read()
        except self._errores as exc:
            logger.error("No se pudo leer la foto en MinIO: %s", type(exc).__name__)
            raise ServicioNoDisponible("No se pudo leer la foto del documento.") from exc

    def eliminar(self, key: str) -> None:
        try:
            self._cliente.delete_object(Bucket=self._bucket, Key=key)
        except self._errores as exc:
            logger.error("No se pudo borrar una foto de MinIO: %s", type(exc).__name__)
            raise ServicioNoDisponible("No se pudo borrar la foto del documento.") from exc


def _cliente_s3():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.MINIO_ENDPOINT_URL,
        aws_access_key_id=settings.MINIO_ACCESS_KEY,
        aws_secret_access_key=settings.MINIO_SECRET_KEY,
        region_name=settings.MINIO_REGION,
        config=Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 2}),
    )


class AlmacenSinConfigurar:
    def guardar(self, key: str, data: bytes) -> None:
        raise ServicioNoDisponible("El almacén de fotos (MINIO_ENDPOINT_URL) no está configurado.")

    def obtener(self, key: str) -> bytes:
        raise ServicioNoDisponible("El almacén de fotos (MINIO_ENDPOINT_URL) no está configurado.")

    def eliminar(self, key: str) -> None:
        raise ServicioNoDisponible("El almacén de fotos (MINIO_ENDPOINT_URL) no está configurado.")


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


class PadresHttp:
    """Cédula y nombres del padre que el colegio vinculó, leídos de `ms-identidades` y no del cuerpo (#28)."""

    def __init__(self, base_url: str, token_servicio: str, *, timeout: float, http=None) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token_servicio
        self._timeout = timeout
        self._http = http or _pool()

    def datos_padre(self, *, institucion_id: int, perfil_id: int) -> dict | None:
        """`{cedula, nombres, apellidos}`, o `None` si el perfil no es padre activo de ese plantel."""
        try:
            respuesta = self._http.request(
                "GET",
                f"{self._base_url}{RUTA_PADRE.format(perfil_id=int(perfil_id))}",
                fields={"institucion_id": str(int(institucion_id))},
                headers={"Accept": "application/json", "X-Internal-Service-Token": self._token},
                timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
                redirect=False,
            )
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            raise ServicioNoDisponible("No se pudo contactar a ms-identidades.") from exc
        if respuesta.status == 404:
            return None
        if respuesta.status != 200:
            raise ServicioNoDisponible(f"ms-identidades respondió HTTP {respuesta.status}.")
        try:
            datos = json.loads(respuesta.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServicioNoDisponible("ms-identidades devolvió una respuesta inválida.") from exc
        campos = ("cedula", "nombres", "apellidos")
        if not (
            isinstance(datos, dict)
            and _mismo(datos.get("perfil_id"), perfil_id)
            and all(isinstance(datos.get(c), str) and datos[c] for c in campos)
        ):
            raise ServicioNoDisponible("ms-identidades devolvió una respuesta inesperada.")
        return {c: datos[c] for c in campos}


class PadresSinConfigurar:
    def datos_padre(self, **datos) -> dict | None:
        raise ServicioNoDisponible("Los datos del padre (MS_IDENTIDADES_URL) no están configurados.")


def padres():
    """Con el token de servicio: la llamada la origina `ms-estudiantes`, no una persona."""
    if not (settings.MS_IDENTIDADES_URL and settings.INTERNAL_SERVICE_TOKEN):
        return PadresSinConfigurar()
    return PadresHttp(
        settings.MS_IDENTIDADES_URL, settings.INTERNAL_SERVICE_TOKEN, timeout=settings.MS_IDENTIDADES_TIMEOUT_SECONDS
    )


def vinculos(token: str):
    """Vínculos con el JWT de quien hace la petición."""
    if not settings.MS_ESTUDIANTES_URL:
        return VinculosSinConfigurar()
    return VinculosHttp(settings.MS_ESTUDIANTES_URL, token, timeout=settings.MS_ESTUDIANTES_TIMEOUT_SECONDS)


_almacen = None


def almacen():
    """Un solo cliente por proceso: boto3 tarda en crearlo. Sin `MINIO_ENDPOINT_URL`, 503 al usarlo."""
    global _almacen
    if not settings.MINIO_ENDPOINT_URL:
        return AlmacenSinConfigurar()
    with _candado:
        if _almacen is None:
            _almacen = AlmacenS3()
        return _almacen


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
