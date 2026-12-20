"""Re-exporta el validador único y cifrado Fernet centralizado en shared.fotos_documento."""
from shared.fotos_documento import (
    MAGIC_JPEG,
    MAGIC_PNG,
    MAX_FOTO_BYTES,
    MAX_PIXELS,
    MIN_LADO_PX,
    FotoDocumentoInvalidaError,
    _construir_fernet,
    _detectar_formato_por_magia,
    cifrar_foto_documento,
    descifrar_foto_documento,
    validar_y_sanitizar_imagen,
)

__all__ = [
    "MAGIC_JPEG",
    "MAGIC_PNG",
    "MAX_FOTO_BYTES",
    "MAX_PIXELS",
    "MIN_LADO_PX",
    "FotoDocumentoInvalidaError",
    "_construir_fernet",
    "_detectar_formato_por_magia",
    "cifrar_foto_documento",
    "descifrar_foto_documento",
    "validar_y_sanitizar_imagen",
]
