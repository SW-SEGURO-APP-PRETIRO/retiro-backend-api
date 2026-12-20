"""Validador único de fotos de documento, strip de metadatos y cifrado Fernet (BE-2.3 / FDP_ITC.1).

Reutilizable por `ms-estudiantes`, `ms-identidades` (foto de documento del padre, BE-1.8)
y `ms-cuidadores` (fotos PNG de cuidadores, BE-2.4).
"""
from io import BytesIO
import warnings

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_FOTO_BYTES = 5_242_880  # 5 MB exactos
MIN_LADO_PX = 200
MAX_PIXELS = 20_000_000  # 20 megapíxeles
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

MAGIC_PNG = b"\x89PNG\r\n\x1a\n"
MAGIC_JPEG = b"\xff\xd8\xff"


class FotoDocumentoInvalidaError(ValueError):
    """Se lanza cuando la imagen incumple tamaño, cabecera mágica, dimensiones o cifrado."""


def _detectar_formato_por_magia(raw_bytes: bytes, *, solo_png: bool) -> tuple[str, str]:
    if raw_bytes.startswith(MAGIC_PNG):
        return "PNG", "image/png"
    if not solo_png and raw_bytes.startswith(MAGIC_JPEG):
        return "JPEG", "image/jpeg"
    if solo_png:
        raise FotoDocumentoInvalidaError(
            "Formato inválido: solo se permite imagen PNG con cabecera mágica válida."
        )
    raise FotoDocumentoInvalidaError(
        "Formato inválido: solo se permiten imágenes PNG o JPEG con cabecera mágica válida."
    )


def validar_y_sanitizar_imagen(raw_bytes: bytes, *, solo_png: bool = False) -> tuple[bytes, str]:
    """Valida cabecera mágica, decodificación real, dimensiones y recodifica sin metadatos."""
    if not raw_bytes:
        raise FotoDocumentoInvalidaError("El archivo de imagen está vacío.")
    if len(raw_bytes) > MAX_FOTO_BYTES:
        raise FotoDocumentoInvalidaError(
            f"El archivo supera el tamaño máximo permitido de {MAX_FOTO_BYTES} bytes."
        )

    formato_esperado, mime_type = _detectar_formato_por_magia(raw_bytes, solo_png=solo_png)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw_bytes)) as img_verificacion:
                if img_verificacion.format != formato_esperado:
                    raise FotoDocumentoInvalidaError(
                        "El contenido decodificado no coincide con la cabecera mágica."
                    )
                width, height = img_verificacion.size
                if width < MIN_LADO_PX or height < MIN_LADO_PX:
                    raise FotoDocumentoInvalidaError(
                        f"La imagen debe medir al menos {MIN_LADO_PX}x{MIN_LADO_PX} píxeles."
                    )
                if width * height > MAX_PIXELS:
                    raise FotoDocumentoInvalidaError("La imagen supera el máximo permitido de 20 megapíxeles.")
                img_verificacion.verify()

            with Image.open(BytesIO(raw_bytes)) as img_raw:
                img_raw.load()
                img_orientada = ImageOps.exif_transpose(img_raw)
                width, height = img_orientada.size
                if width < MIN_LADO_PX or height < MIN_LADO_PX:
                    raise FotoDocumentoInvalidaError(
                        f"La imagen debe medir al menos {MIN_LADO_PX}x{MIN_LADO_PX} píxeles."
                    )
                if width * height > MAX_PIXELS:
                    raise FotoDocumentoInvalidaError("La imagen supera el máximo permitido de 20 megapíxeles.")

                if formato_esperado == "PNG":
                    tiene_alpha = img_orientada.mode in ("RGBA", "LA") or (
                        img_orientada.mode == "P" and "transparency" in img_orientada.info
                    )
                    modo_destino = "RGBA" if tiene_alpha else "RGB"
                else:
                    modo_destino = "RGB"

                img_convertida = (
                    img_orientada
                    if img_orientada.mode == modo_destino
                    else img_orientada.convert(modo_destino)
                )
                # Construir desde píxeles puros descarta EXIF, GPS, XMP, ICC y comentarios.
                img_sin_metadatos = Image.frombytes(
                    img_convertida.mode,
                    img_convertida.size,
                    img_convertida.tobytes(),
                )
                salida = BytesIO()
                if formato_esperado == "PNG":
                    img_sin_metadatos.save(salida, format="PNG", optimize=True)
                else:
                    img_sin_metadatos.save(salida, format="JPEG", quality=90)
                return salida.getvalue(), mime_type
    except FotoDocumentoInvalidaError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        KeyError,
    ) as exc:
        raise FotoDocumentoInvalidaError("La imagen está corrupta o excede el máximo permitido de 20 megapíxeles.") from exc


def _construir_fernet(fernet_key: str | bytes | None = None) -> Fernet:
    clave = fernet_key if fernet_key is not None else settings.FERNET_KEY
    clave_bytes = clave.encode("utf-8") if isinstance(clave, str) else clave
    return Fernet(clave_bytes)


def cifrar_foto_documento(
    raw_bytes: bytes,
    *,
    solo_png: bool = False,
    fernet_key: str | bytes | None = None,
) -> tuple[bytes, str]:
    """Valida, limpia metadatos y cifra la imagen con Fernet antes de enviarla a MinIO/S3."""
    limpia_bytes, mime_type = validar_y_sanitizar_imagen(raw_bytes, solo_png=solo_png)
    token_cifrado = _construir_fernet(fernet_key).encrypt(limpia_bytes)
    return token_cifrado, mime_type


def descifrar_foto_documento(
    ciphertext: bytes,
    *,
    fernet_key: str | bytes | None = None,
) -> tuple[bytes, str]:
    """Descifra en memoria un objeto Fernet y determina su MIME por cabecera mágica."""
    if not ciphertext:
        raise FotoDocumentoInvalidaError("El objeto cifrado está vacío.")
    try:
        plaintext = _construir_fernet(fernet_key).decrypt(ciphertext)
    except InvalidToken as exc:
        raise FotoDocumentoInvalidaError("No se pudo descifrar la fotografía del documento.") from exc

    _, mime_type = _detectar_formato_por_magia(plaintext, solo_png=False)
    return plaintext, mime_type
