from types import SimpleNamespace

import pytest

from identidades.models import MembresiaInstitucion, PerfilPersona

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


@pytest.fixture
def admin(db):
    crear_perfil(10)
    crear_membresia(10, "ADMIN_ESCOLAR")
    return actor()
