from io import BytesIO
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

PLANTEL = 1
OTRO_PLANTEL = 2


def cedula(numero: int) -> str:
    """Cédula válida y distinta para cada número: calcula el dígito verificador."""
    base = f"17{numero:07d}"
    suma = 0
    for i, c in enumerate(base):
        n = int(c) * (2 if i % 2 == 0 else 1)
        suma += n - 9 if n > 9 else n
    return f"{base}{(10 - suma % 10) % 10}"


def imagen(ancho=200, alto=200, formato="PNG", modo="RGB", **opciones) -> bytes:
    salida = BytesIO()
    Image.new(modo, (ancho, alto)).save(salida, format=formato, **opciones)
    return salida.getvalue()


def subida(contenido=None, nombre="cedula.png", tipo="image/png") -> SimpleUploadedFile:
    return SimpleUploadedFile(nombre, imagen() if contenido is None else contenido, tipo)


def actor(rol="PADRE", institucion_id=PLANTEL, step_up=True, perfil_id=10):
    """Mismos atributos que shared.jwt_auth.Usuario: `sub` y `perfil_id` son texto en el JWT."""
    return SimpleNamespace(
        id=str(perfil_id), perfil_id=str(perfil_id), rol=rol, institucion_id=institucion_id, step_up=step_up
    )


class AlmacenEnMemoria:
    def __init__(self):
        self.objetos = {}

    def guardar(self, key, data):
        self.objetos[key] = data

    def eliminar(self, key):
        del self.objetos[key]


@pytest.fixture
def almacen():
    return AlmacenEnMemoria()


@pytest.fixture
def datos(almacen):
    return {"cedula": cedula(1), "nombres": "Rosa", "apellidos": "Mena", "foto": subida(), "almacen": almacen}
