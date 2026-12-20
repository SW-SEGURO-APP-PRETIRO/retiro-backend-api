"""Foto del documento del cuidador (FDP_ITC.1): solo PNG.

Este módulo lee el archivo subido. La validación, la limpieza de metadatos y el cifrado son
los de `shared.fotos_documento`, comunes a todos los servicios.
"""
from django.core.exceptions import ValidationError

from shared.fotos_documento import (
    MAGIC_PNG,
    MAX_FOTO_BYTES,
    MAX_PIXELS,
    MIN_LADO_PX,
    FotoDocumentoInvalidaError,
    cifrar_foto_documento,
)

MAX_BYTES = MAX_FOTO_BYTES
MAX_PIXELES = MAX_PIXELS
CABECERA_PNG = MAGIC_PNG

__all__ = ["CABECERA_PNG", "MAX_BYTES", "MAX_PIXELES", "MIN_LADO_PX", "cifrar_png"]


def cifrar_png(foto) -> bytes:
    """Recibe el archivo subido (`UploadedFile`) y devuelve la imagen limpia y cifrada."""
    try:
        cifrada, _ = cifrar_foto_documento(_leer(foto), solo_png=True)
    except FotoDocumentoInvalidaError as exc:
        raise _error(str(exc)) from exc
    return cifrada


def _leer(foto) -> bytes:
    # Un archivo sin nombre o sin tipo se rechaza igual que uno que no es PNG.
    nombre = (getattr(foto, "name", None) or "").lower()
    if not nombre.endswith(".png") or getattr(foto, "content_type", None) != "image/png":
        raise _error("La foto debe ser un archivo PNG.")
    # Un byte más que el límite basta para detectar el exceso sin leer el archivo entero.
    contenido = foto.read(MAX_BYTES + 1)
    if not contenido:
        raise _error("El archivo está vacío.")
    if len(contenido) > MAX_BYTES:
        raise _error("La foto supera el máximo de 5 MB.")
    return contenido


def _error(mensaje: str) -> ValidationError:
    return ValidationError({"foto_documento": mensaje})
