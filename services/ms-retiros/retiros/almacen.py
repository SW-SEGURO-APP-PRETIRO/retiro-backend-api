"""Evidencia cifrada de la entrega en MinIO/S3. La base solo guarda la clave del objeto."""
import logging
from typing import Protocol

from django.conf import settings

from retiros.puertos import ServicioNoDisponible

logger = logging.getLogger(__name__)


class ObjetoAusente(Exception):
    """El objeto no está en el bucket. No es una caída del almacén."""


class Almacen(Protocol):
    def guardar(self, clave: str, datos: bytes) -> None: ...

    def obtener(self, clave: str) -> bytes: ...

    def eliminar(self, clave: str) -> None: ...


class AlmacenS3:
    def __init__(self):
        import boto3
        from botocore.config import Config

        self._errores = _errores_boto()
        self._bucket = settings.MINIO_BUCKET_EVIDENCIAS
        self._cliente = boto3.client(
            "s3",
            endpoint_url=settings.MINIO_ENDPOINT_URL,
            aws_access_key_id=settings.MINIO_ACCESS_KEY,
            aws_secret_access_key=settings.MINIO_SECRET_KEY,
            region_name=settings.MINIO_REGION,
            config=Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 2}),
        )

    def guardar(self, clave: str, datos: bytes) -> None:
        try:
            self._cliente.put_object(
                Bucket=self._bucket, Key=clave, Body=datos, ContentType="application/octet-stream"
            )
        except self._errores as exc:
            logger.error("No se pudo guardar la evidencia: %s", type(exc).__name__)
            raise ServicioNoDisponible("No se pudo guardar la evidencia.") from exc

    def obtener(self, clave: str) -> bytes:
        try:
            respuesta = self._cliente.get_object(Bucket=self._bucket, Key=clave)
            return respuesta["Body"].read()
        except self._errores as exc:
            if _objeto_ausente(exc):
                raise ObjetoAusente("La evidencia ya no está disponible.") from None
            logger.error("No se pudo leer la evidencia: %s", type(exc).__name__)
            raise ServicioNoDisponible("No se pudo leer la evidencia.") from None

    def eliminar(self, clave: str) -> None:
        try:
            self._cliente.delete_object(Bucket=self._bucket, Key=clave)
        except self._errores as exc:
            if _objeto_ausente(exc):
                return
            logger.error("No se pudo borrar la evidencia: %s", type(exc).__name__)
            raise ServicioNoDisponible("No se pudo borrar la evidencia.") from exc


def _objeto_ausente(exc: Exception) -> bool:
    respuesta = getattr(exc, "response", None)
    if not isinstance(respuesta, dict):
        return False
    error = respuesta.get("Error")
    if not isinstance(error, dict):
        return False
    return error.get("Code") in {"NoSuchKey", "404"}


def _errores_boto() -> tuple[type[Exception], ...]:
    from botocore.exceptions import BotoCoreError, ClientError

    return (BotoCoreError, ClientError)


class AlmacenEnMemoria:
    """Para las pruebas: no necesita MinIO."""

    def __init__(self):
        self.objetos: dict[str, bytes] = {}

    def guardar(self, clave: str, datos: bytes) -> None:
        self.objetos[clave] = bytes(datos)

    def obtener(self, clave: str) -> bytes:
        objeto = self.objetos.get(clave)
        if objeto is None:
            raise ObjetoAusente("La evidencia ya no está disponible.")
        return bytes(objeto)

    def eliminar(self, clave: str) -> None:
        self.objetos.pop(clave, None)


class AlmacenSinConfigurar:
    """Sin `MINIO_ENDPOINT_URL` no se guarda ninguna evidencia."""

    def guardar(self, clave: str, datos: bytes) -> None:
        raise ServicioNoDisponible("No se pudo guardar la evidencia.")

    def obtener(self, clave: str) -> bytes:
        raise ServicioNoDisponible("No se pudo leer la evidencia.")

    def eliminar(self, clave: str) -> None:
        # Sin bucket no se puede afirmar que el objeto desapareció.
        raise ServicioNoDisponible("No se pudo borrar la evidencia.")


_almacen: Almacen | None = None


def almacen() -> Almacen:
    global _almacen
    if _almacen is None:
        _almacen = AlmacenS3() if settings.MINIO_ENDPOINT_URL else AlmacenSinConfigurar()
    return _almacen


def usar(nuevo: Almacen | None) -> None:
    """Para las pruebas: reemplaza el almacén. `None` vuelve a leerlo de settings."""
    global _almacen
    _almacen = nuevo
