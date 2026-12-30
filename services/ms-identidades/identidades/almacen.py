"""Fotos cifradas del documento del padre en MinIO/S3 (BE-1.8). La base solo guarda la clave del objeto."""
import logging
from typing import Protocol

from django.conf import settings

from identidades.errores import FotoNoLegible, ServicioNoDisponible

logger = logging.getLogger(__name__)


class Almacen(Protocol):
    def guardar(self, clave: str, datos: bytes) -> None: ...

    def obtener(self, clave: str) -> bytes: ...

    def eliminar(self, clave: str) -> None: ...


class AlmacenS3:
    def __init__(self):
        # Se importa aquí: el worker de avisos usa la misma configuración y no necesita boto3.
        import boto3
        from botocore.config import Config

        self._errores = _errores_boto()
        self._bucket = settings.MINIO_BUCKET_DOCUMENTOS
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
            logger.error("No se pudo guardar la foto en MinIO: %s", type(exc).__name__)
            raise ServicioNoDisponible from exc

    def obtener(self, clave: str) -> bytes:
        try:
            respuesta = self._cliente.get_object(Bucket=self._bucket, Key=clave)
            return respuesta["Body"].read()
        except self._errores as exc:
            # Sin la clave ni el texto de boto: el error de S3 puede citarla.
            if _objeto_ausente(exc):
                raise FotoNoLegible from None
            logger.error("No se pudo leer la foto en MinIO: %s", type(exc).__name__)
            raise ServicioNoDisponible from None

    def eliminar(self, clave: str) -> None:
        try:
            self._cliente.delete_object(Bucket=self._bucket, Key=clave)
        except self._errores as exc:
            logger.error("No se pudo borrar la foto %s de MinIO: %s", clave, type(exc).__name__)
            raise ServicioNoDisponible from exc


def _objeto_ausente(exc: Exception) -> bool:
    """El objeto no está. Una caída de red o de MinIO no entra aquí."""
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
            raise FotoNoLegible
        return bytes(objeto)

    def eliminar(self, clave: str) -> None:
        self.objetos.pop(clave, None)


class AlmacenSinConfigurar:
    """Sin `MINIO_ENDPOINT_URL` no se guarda ninguna foto: el alta del padre responde 503."""

    def guardar(self, clave: str, datos: bytes) -> None:
        raise ServicioNoDisponible

    def obtener(self, clave: str) -> bytes:
        raise ServicioNoDisponible

    def eliminar(self, clave: str) -> None:
        raise ServicioNoDisponible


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
