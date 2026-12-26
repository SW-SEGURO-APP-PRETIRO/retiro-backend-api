from io import BytesIO

import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from cuidadores import fotos
from tests.conftest import imagen, subida


def abrir(cifrada: bytes) -> Image.Image:
    return Image.open(BytesIO(Fernet(settings.FERNET_KEY).decrypt(cifrada)))


def test_cifra_y_conserva_la_imagen():
    cifrada = fotos.cifrar_png(subida(imagen(300, 200)))
    assert not cifrada.startswith(fotos.CABECERA_PNG)
    assert (abrir(cifrada).format, abrir(cifrada).size) == ("PNG", (300, 200))


def test_elimina_metadatos_y_aplica_la_orientacion():
    texto = PngInfo()
    texto.add_text("Comment", "dato privado")
    exif = Image.Exif()
    exif[0x0112] = 6  # girada 90 grados
    exif[0x010F] = "marca del telefono"
    limpia = abrir(fotos.cifrar_png(subida(imagen(300, 200, pnginfo=texto, exif=exif))))
    limpia.load()
    assert limpia.size == (200, 300)
    assert limpia.info == {}
    assert not limpia.getexif()


def test_conserva_la_transparencia():
    assert abrir(fotos.cifrar_png(subida(imagen(modo="RGBA")))).mode == "RGBA"


@pytest.mark.parametrize(
    "archivo",
    [
        subida(nombre="cedula.jpg"),
        subida(tipo="image/jpeg"),
        subida(imagen(formato="JPEG")),
        subida(b""),
        subida(b"\x89PNG\r\n\x1a\n" + b"basura" * 50),
        subida(imagen()[:-40]),
        subida(imagen(199, 200)),
        subida(imagen(5000, 4001, modo="1")),
        subida(imagen(20000, 10000, modo="1")),
    ],
    ids=["extension", "mime", "jpeg", "vacio", "corrupto", "cortado", "pequena", "20mp", "bomba"],
)
def test_rechaza(archivo):
    with pytest.raises(ValidationError) as error:
        fotos.cifrar_png(archivo)
    assert list(error.value.message_dict) == ["foto_documento"]


def test_archivo_sin_nombre_es_error_de_validacion():
    archivo = subida()
    archivo.name = None
    with pytest.raises(ValidationError) as error:
        fotos.cifrar_png(archivo)
    assert list(error.value.message_dict) == ["foto_documento"]


def test_limite_de_5_mb(monkeypatch):
    contenido = imagen()
    monkeypatch.setattr(fotos, "MAX_BYTES", len(contenido))
    fotos.cifrar_png(subida(contenido))
    with pytest.raises(ValidationError, match="5 MB"):
        fotos.cifrar_png(subida(contenido + b"x"))


def test_acepta_20_megapixeles_exactos():
    fotos.cifrar_png(subida(imagen(5000, 4000, modo="1")))


def test_limites_del_requisito():
    assert (fotos.MAX_BYTES, fotos.MIN_LADO_PX, fotos.MAX_PIXELES) == (5_242_880, 200, 20_000_000)
