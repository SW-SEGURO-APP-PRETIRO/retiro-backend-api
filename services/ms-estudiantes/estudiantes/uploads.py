"""Parser multipart y manejador de subida acotados a MAX_FOTO_BYTES antes de cargar en memoria."""
import os
from io import BytesIO, UnsupportedOperation

from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.files.uploadhandler import MemoryFileUploadHandler, StopFutureHandlers
from django.http.multipartparser import MultiPartParser as DjangoMultiPartParser
from django.http.multipartparser import MultiPartParserError
from rest_framework import status
from rest_framework.exceptions import APIException, ParseError
from rest_framework.parsers import MultiPartParser
from rest_framework.settings import api_settings

from estudiantes.fotos import MAX_FOTO_BYTES

MAX_MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_MULTIPART_BODY_BYTES = MAX_FOTO_BYTES + MAX_MULTIPART_OVERHEAD_BYTES


class ArchivoFotoDemasiadoGrande(APIException):
    """Se lanza cuando la subida multipart supera el límite permitido de 5 MB."""

    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_code = "payload_too_large"
    default_detail = {
        "detalle": f"El archivo supera el tamaño máximo permitido de {MAX_FOTO_BYTES} bytes."
    }

    def __init__(self, detail: str | None = None) -> None:
        mensaje = detail or f"El archivo supera el tamaño máximo permitido de {MAX_FOTO_BYTES} bytes."
        super().__init__(detail={"detalle": mensaje})


class _BoundedStream:
    """Envuelve el stream de entrada para abortar en cuanto supera max_bytes."""

    def __init__(self, stream, max_bytes: int = MAX_MULTIPART_BODY_BYTES) -> None:
        self._stream = stream
        self._max_bytes = max_bytes
        self._bytes_leidos = 0

    def _contar(self, chunk: bytes) -> bytes:
        self._bytes_leidos += len(chunk)
        if self._bytes_leidos > self._max_bytes:
            raise ArchivoFotoDemasiadoGrande()
        return chunk

    def read(self, size: int = -1) -> bytes:
        if size is not None and size > 0:
            restante = self._max_bytes - self._bytes_leidos
            if restante < 0:
                raise ArchivoFotoDemasiadoGrande()
            chunk = self._stream.read(min(size, restante + 1))
        else:
            chunk = self._stream.read(self._max_bytes - self._bytes_leidos + 1)
        return self._contar(chunk)

    def readline(self, size: int = -1) -> bytes:
        if size is not None and size > 0:
            chunk = self._stream.readline(size)
        else:
            chunk = self._stream.readline(self._max_bytes - self._bytes_leidos + 1)
        return self._contar(chunk)


class BoundedMemoryFileUploadHandler(MemoryFileUploadHandler):
    """Mantiene la subida en memoria pero aborta con 413 al superar max_file_bytes."""

    def __init__(
        self,
        request=None,
        max_file_bytes: int = MAX_FOTO_BYTES,
        max_multipart_bytes: int = MAX_MULTIPART_BODY_BYTES,
    ) -> None:
        super().__init__(request=request)
        self.max_file_bytes = max_file_bytes
        self.max_multipart_bytes = max_multipart_bytes
        self._bytes_archivo = 0

    def handle_raw_input(self, input_data, META, content_length, boundary, encoding=None):
        stream = getattr(input_data, "_stream", input_data)
        try:
            longitud_real = stream.seek(0, os.SEEK_END)
        except (UnsupportedOperation, AttributeError):
            longitud_real = content_length
        else:
            stream.seek(0)
        if longitud_real is not None and longitud_real > self.max_multipart_bytes:
            raise ArchivoFotoDemasiadoGrande()
        if content_length is not None and content_length > self.max_multipart_bytes:
            raise ArchivoFotoDemasiadoGrande()
        self.activated = True

    def new_file(self, *args, **kwargs):
        super(MemoryFileUploadHandler, self).new_file(*args, **kwargs)
        self._bytes_archivo = 0
        if self.content_length is not None and self.content_length > self.max_file_bytes:
            raise ArchivoFotoDemasiadoGrande()
        self.activated = True
        self.file = BytesIO()
        raise StopFutureHandlers()

    def receive_data_chunk(self, raw_data, start):
        self._bytes_archivo += len(raw_data)
        if self._bytes_archivo > self.max_file_bytes:
            raise ArchivoFotoDemasiadoGrande()
        self.file.write(raw_data)

    def file_complete(self, file_size):
        if file_size > self.max_file_bytes:
            raise ArchivoFotoDemasiadoGrande()
        self.file.seek(0)
        return InMemoryUploadedFile(
            file=self.file,
            field_name=self.field_name,
            name=self.file_name,
            content_type=self.content_type,
            size=file_size,
            charset=self.charset,
            content_type_extra=self.content_type_extra,
        )


class LimitedMultiPartParser(MultiPartParser):
    """Parser multipart que rechaza cuerpos y partes de archivo mayores a MAX_FOTO_BYTES."""

    def parse(self, stream, media_type=None, parser_context=None):
        parser_context = parser_context or {}
        request = parser_context["request"]
        encoding = parser_context.get("encoding") or api_settings.DEFAULT_CHARSET
        meta = request.META.copy()
        meta["CONTENT_TYPE"] = media_type

        content_length_raw = meta.get("CONTENT_LENGTH")
        if content_length_raw not in (None, ""):
            try:
                if int(content_length_raw) > MAX_MULTIPART_BODY_BYTES:
                    raise ArchivoFotoDemasiadoGrande()
            except ValueError:
                pass

        stream_acotado = _BoundedStream(stream, max_bytes=MAX_MULTIPART_BODY_BYTES)
        upload_handlers = [BoundedMemoryFileUploadHandler(request=request)]

        try:
            parser = DjangoMultiPartParser(meta, stream_acotado, upload_handlers, encoding)
            data, files = parser.parse()
            return self._wrap_data_and_files(data, files)
        except ArchivoFotoDemasiadoGrande:
            raise
        except MultiPartParserError as exc:
            raise ParseError(f"Multipart form parse error - {exc}") from exc

    @staticmethod
    def _wrap_data_and_files(data, files):
        from rest_framework.parsers import DataAndFiles

        return DataAndFiles(data, files)
