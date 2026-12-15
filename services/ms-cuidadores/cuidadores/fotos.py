"""Validación y cifrado de la foto del documento del cuidador (FDP_ITC.1).

Mismas reglas que `services/ms-estudiantes/estudiantes/fotos.py` (PR #54), limitadas a PNG.
Cuando ese validador pase a `shared/`, este archivo debe usarlo en lugar del propio.
"""
import warnings
from io import BytesIO

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps

MAX_BYTES = 5_242_880
MIN_LADO_PX = 200
MAX_PIXELES = 20_000_000
CABECERA_PNG = b"\x89PNG\r\n\x1a\n"


def cifrar_png(foto) -> bytes:
    """Recibe el archivo subido (`UploadedFile`) y devuelve la imagen limpia y cifrada."""
    return Fernet(settings.FERNET_KEY).encrypt(_limpiar(_leer(foto)))


def _leer(foto) -> bytes:
    if not foto.name.lower().endswith(".png") or foto.content_type != "image/png":
        raise _error("La foto debe ser un archivo PNG.")
    # Un byte más que el límite basta para detectar el exceso sin leer el archivo entero.
    contenido = foto.read(MAX_BYTES + 1)
    if not contenido:
        raise _error("El archivo está vacío.")
    if len(contenido) > MAX_BYTES:
        raise _error("La foto supera el máximo de 5 MB.")
    if not contenido.startswith(CABECERA_PNG):
        raise _error("El contenido del archivo no es PNG.")
    return contenido


def _limpiar(contenido: bytes) -> bytes:
    """Decodifica de verdad y vuelve a codificar solo los píxeles, sin metadatos."""
    try:
        with warnings.catch_warnings():
            # Las medidas se comprueban abajo, antes de decodificar los píxeles.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(BytesIO(contenido), formats=["PNG"]) as imagen:
                ancho, alto = imagen.size
                if min(ancho, alto) < MIN_LADO_PX:
                    raise _error(f"Cada lado debe medir al menos {MIN_LADO_PX} píxeles.")
                if ancho * alto > MAX_PIXELES:
                    raise _error("La foto supera el máximo de 20 megapíxeles.")
                orientada = ImageOps.exif_transpose(imagen)
                orientada = orientada.convert("RGBA" if orientada.has_transparency_data else "RGB")
    except ValidationError:
        raise
    except Exception as exc:  # Pillow lanza tipos muy distintos ante un archivo dañado.
        raise _error("La foto está dañada o no se puede abrir.") from exc

    # Una imagen nueva no hereda EXIF, GPS, perfiles ni comentarios.
    limpia = Image.new(orientada.mode, orientada.size)
    limpia.paste(orientada)
    salida = BytesIO()
    limpia.save(salida, format="PNG")
    return salida.getvalue()


def _error(mensaje: str) -> ValidationError:
    return ValidationError({"foto_documento": mensaje})
