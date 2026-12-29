from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from cuidadores import puertos

PLANTEL = 1
OTRO_PLANTEL = 2
ESTUDIANTE = 5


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

    def obtener(self, key):
        try:
            return self.objetos[key]
        except KeyError as exc:
            raise KeyError("objeto") from exc

    def eliminar(self, key):
        del self.objetos[key]


@pytest.fixture
def almacen():
    return AlmacenEnMemoria()


@pytest.fixture
def datos(almacen):
    return {"cedula": cedula(1), "nombres": "Rosa", "apellidos": "Mena", "foto": subida(), "almacen": almacen}


def hoy(dias=0):
    return timezone.localdate() + timedelta(days=dias)


class Vinculos:
    """Doble de la consulta a ms-estudiantes: representan los perfiles dados, para ESTUDIANTE."""

    def __init__(self, *perfiles):
        self.perfiles = perfiles

    def es_representante(self, *, institucion_id, perfil_id, estudiante_id):
        return institucion_id == PLANTEL and estudiante_id == ESTUDIANTE and perfil_id in self.perfiles


VINCULOS = Vinculos(10)


class PadresDoble:
    """Doble de ms-identidades: solo conoce a los padres activos que se le indiquen."""

    def __init__(self):
        self.activos = {(PLANTEL, 10): {"cedula": cedula(50), "nombres": "Luis", "apellidos": "Mena"}}
        self.consultas = []

    def datos_padre(self, *, institucion_id, perfil_id):
        self.consultas.append((institucion_id, perfil_id))
        return self.activos.get((institucion_id, perfil_id))


@pytest.fixture
def padres(monkeypatch):
    doble = PadresDoble()
    monkeypatch.setattr(puertos, "padres", lambda: doble)
    return doble


@pytest.fixture
def solicitar(almacen):
    from cuidadores.autorizaciones import solicitar_fijo

    def _solicitar(numero=1, quien=None, vinculos=VINCULOS):
        return solicitar_fijo(
            quien or actor(), estudiante_id=ESTUDIANTE, cedula=cedula(numero), nombres="Rosa", apellidos="Mena",
            correo=f"rosa{numero}@example.com", foto=subida(), almacen=almacen, vinculos=vinculos,
        )

    return _solicitar


@pytest.fixture
def temporal(almacen):
    from cuidadores.autorizaciones import crear_temporal

    def _temporal(numero=1, inicio=0, fin=0, quien=None, vinculos=VINCULOS):
        return crear_temporal(
            quien or actor(), estudiante_id=ESTUDIANTE, cedula=cedula(numero), nombres="Rosa", apellidos="Mena",
            foto=subida(), almacen=almacen, vinculos=vinculos, fecha_inicio=hoy(inicio), fecha_fin=hoy(fin),
        )

    return _temporal
