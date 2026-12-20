"""Cliente desacoplado de Object Storage (MinIO / S3) para fotos cifradas."""
from typing import Protocol

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings


class ObjectStorageError(RuntimeError):
    """Error al interactuar con el almacenamiento de objetos."""


class ObjectStorageBackend(Protocol):
    def guardar(self, key: str, data: bytes) -> None: ...

    def obtener(self, key: str) -> bytes: ...

    def eliminar(self, key: str) -> None: ...


class S3MinioStorage:
    """Almacenamiento en MinIO/S3 mediante boto3 usando credenciales desde entorno."""

    def __init__(self) -> None:
        self._bucket = settings.MINIO_BUCKET_DOCUMENTOS
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.MINIO_ENDPOINT_URL,
            aws_access_key_id=settings.MINIO_ACCESS_KEY,
            aws_secret_access_key=settings.MINIO_SECRET_KEY,
            region_name=settings.MINIO_REGION,
        )

    def _asegurar_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError as exc:
            codigo = str(exc.response.get("Error", {}).get("Code", ""))
            if codigo in {"404", "NoSuchBucket", "NotFound"}:
                self._client.create_bucket(Bucket=self._bucket)
            else:
                raise ObjectStorageError("No se pudo verificar el bucket de almacenamiento.") from exc

    def guardar(self, key: str, data: bytes) -> None:
        try:
            self._asegurar_bucket()
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType="application/octet-stream",
            )
        except (ClientError, BotoCoreError) as exc:
            raise ObjectStorageError("Error al guardar la fotografía cifrada.") from exc

    def obtener(self, key: str) -> bytes:
        try:
            respuesta = self._client.get_object(Bucket=self._bucket, Key=key)
            return respuesta["Body"].read()
        except (ClientError, BotoCoreError) as exc:
            raise ObjectStorageError("Error al recuperar la fotografía cifrada.") from exc

    def eliminar(self, key: str) -> None:
        if not key:
            return
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            raise ObjectStorageError("Error al eliminar la fotografía cifrada.") from exc


class InMemoryObjectStorage:
    """Implementación en memoria para pruebas aisladas sin MinIO."""

    def __init__(self) -> None:
        self.objetos: dict[str, bytes] = {}

    def guardar(self, key: str, data: bytes) -> None:
        self.objetos[key] = bytes(data)

    def obtener(self, key: str) -> bytes:
        if key not in self.objetos:
            raise ObjectStorageError(f"Objeto no encontrado: {key}")
        return self.objetos[key]

    def eliminar(self, key: str) -> None:
        self.objetos.pop(key, None)


_storage_backend: ObjectStorageBackend | None = None


def get_object_storage() -> ObjectStorageBackend:
    global _storage_backend
    if _storage_backend is None:
        _storage_backend = S3MinioStorage()
    return _storage_backend


def set_object_storage(backend: ObjectStorageBackend | None) -> None:
    global _storage_backend
    _storage_backend = backend
