from types import SimpleNamespace

import pytest

from identidades import almacen, altas, cuentas_auth
from shared import marcas_pase
from identidades.models import MembresiaInstitucion, PerfilPersona

PLANTEL = 1
OTRO_PLANTEL = 2
CUENTA = 500  # usuario_id que entrega el doble de ms-auth


def cedula(numero: int) -> str:
    """Cédula válida y distinta para cada número: calcula el dígito verificador."""
    base = f"17{numero:07d}"
    suma = 0
    for i, c in enumerate(base):
        n = int(c) * (2 if i % 2 == 0 else 1)
        suma += n - 9 if n > 9 else n
    return f"{base}{(10 - suma % 10) % 10}"


def crear_perfil(usuario_id: int, **extra) -> PerfilPersona:
    datos = {"cedula": cedula(usuario_id), "nombres": "Ana", "apellidos": "Pérez", **extra}
    return PerfilPersona.objects.create(usuario_id=usuario_id, **datos)


def crear_membresia(usuario_id: int, rol: str, institucion_id: int = PLANTEL, **extra) -> MembresiaInstitucion:
    return MembresiaInstitucion.objects.create(
        usuario_id=usuario_id, institucion_id=institucion_id, rol=rol, **extra
    )


def actor(usuario_id=10, rol="ADMIN_ESCOLAR", institucion_id=PLANTEL, step_up=True):
    """Mismos atributos que shared.jwt_auth.Usuario: `id` viene de `sub` y es texto."""
    return SimpleNamespace(id=str(usuario_id), rol=rol, institucion_id=institucion_id, step_up=step_up)


class _RedisMarcas:
    """Solo `get`/`set`: la baja anota la marca de pases al confirmar."""

    def __init__(self):
        self.datos = {}

    def get(self, clave):
        return self.datos.get(clave)

    def set(self, clave, valor, ex=None):
        self.datos[clave] = valor
        return True


@pytest.fixture(autouse=True)
def marcas_redis(monkeypatch):
    falso = _RedisMarcas()
    monkeypatch.setattr(marcas_pase, "cliente", falso)
    return falso


@pytest.fixture
def admin(db):
    crear_perfil(10)
    crear_membresia(10, "ADMIN_ESCOLAR")
    return actor()


# --- Dobles ---


class CuentasDoble:
    def __init__(self):
        self.llamadas = []
        self.fallos = {}
        self.usuario_id = CUENTA
        self.al_activar = None

    def crear(self, correo):
        self.llamadas.append(("crear", correo))
        if "crear" in self.fallos:
            raise self.fallos["crear"]
        return self.usuario_id

    def activar(self, usuario_id):
        self.llamadas.append(("activar", usuario_id))
        if self.al_activar:
            self.al_activar(usuario_id)
        if "activar" in self.fallos:
            raise self.fallos["activar"]


class AlmacenEspia(almacen.AlmacenEnMemoria):
    def __init__(self):
        super().__init__()
        self.guardadas, self.eliminadas = [], []

    def guardar(self, clave, datos):
        self.guardadas.append(clave)
        super().guardar(clave, datos)

    def eliminar(self, clave):
        self.eliminadas.append(clave)
        super().eliminar(clave)


@pytest.fixture(autouse=True)
def dobles():
    yield
    cuentas_auth.usar(None)
    almacen.usar(None)


@pytest.fixture
def auth():
    doble = CuentasDoble()
    cuentas_auth.usar(doble)
    return doble


@pytest.fixture
def fotos():
    doble = AlmacenEspia()
    almacen.usar(doble)
    return doble


@pytest.fixture
def eventos(monkeypatch):
    publicados = []
    monkeypatch.setattr(altas, "publicar_evento_auditoria", lambda **evento: publicados.append(evento))
    return publicados
