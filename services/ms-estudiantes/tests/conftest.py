"""Fixtures compartidas para las pruebas aisladas de ms-estudiantes."""
from io import BytesIO
import time
import uuid

import jwt
import pytest
from django.conf import settings
from PIL import Image

from estudiantes.cuidadores_client import (
    CuidadoresServicioError,
    TitularConflictoError,
    set_cuidadores_client,
)
from estudiantes.identidades_client import set_identidades_client
from estudiantes.instituciones_client import set_instituciones_client
from estudiantes.permissions import limpiar_cache_institucion_activa
from estudiantes.storage import InMemoryObjectStorage, set_object_storage
from shared import jwt_auth


class FakeRedis:
    def __init__(self) -> None:
        self._sets: dict[str, set[str]] = {}
        self._values: dict[str, str] = {}

    def sadd(self, clave: str, valor: str) -> None:
        self._sets.setdefault(clave, set()).add(valor)

    def srem(self, clave: str, valor: str) -> None:
        self._sets.get(clave, set()).discard(valor)

    def sismember(self, clave: str, valor: str) -> bool:
        return valor in self._sets.get(clave, set())

    def set(self, clave: str, valor: str) -> None:
        self._values[clave] = valor

    def get(self, clave: str) -> str | None:
        return self._values.get(clave)

    def delete(self, clave: str) -> None:
        self._values.pop(clave, None)

    def exists(self, clave: str) -> int:
        return int(clave in self._values or clave in self._sets)

    def clear(self) -> None:
        self._sets.clear()
        self._values.clear()


class InMemoryInstitucionesClient:
    """Cliente en memoria de ms-instituciones para pruebas aisladas."""

    def __init__(self) -> None:
        self.estados: dict[int, str] = {1: "ACTIVA", 2: "ACTIVA"}
        self.cursos_por_institucion: dict[int, set[int]] = {
            1: {1, 2, 3, 4, 5},
            2: {3, 201, 202},
        }
        self.cursos_inactivos: set[tuple[int, int]] = set()
        self.llamadas_estado: int = 0

    def institucion_esta_activa(self, institucion_id: int, *, auth_token: str | None = None) -> bool:
        self.llamadas_estado += 1
        return self.estados.get(institucion_id) == "ACTIVA"

    def curso_pertenece_a_institucion(
        self, institucion_id: int, curso_id: int, *, auth_token: str | None = None
    ) -> bool:
        if (institucion_id, curso_id) in self.cursos_inactivos:
            return False
        return curso_id in self.cursos_por_institucion.get(institucion_id, set())


class InMemoryIdentidadesClient:
    """Cliente en memoria de ms-identidades para pruebas aisladas."""

    def __init__(self) -> None:
        self.padres_por_institucion: dict[int, set[int]] = {
            1: {100, 501, 502, 999},
            2: {200, 701},
        }
        self.llamadas: list[tuple[int, int]] = []

    def padre_pertenece_a_institucion(
        self,
        institucion_id: int,
        padre_perfil_id: int,
        *,
        auth_token: str | None = None,
    ) -> bool:
        self.llamadas.append((institucion_id, padre_perfil_id))
        return padre_perfil_id in self.padres_por_institucion.get(institucion_id, set())


class InMemoryCuidadoresClient:
    """Cliente en memoria de ms-cuidadores para pruebas aisladas."""

    def __init__(self) -> None:
        self.llamadas: list[dict[str, int]] = []
        self.error: Exception | None = None
        self.bloqueados: set[tuple[int, int, int]] = set()

    def autorizar_titular(
        self,
        *,
        institucion_id: int,
        estudiante_id: int,
        perfil_id: int,
    ) -> dict:
        self.llamadas.append(
            {
                "institucion_id": institucion_id,
                "estudiante_id": estudiante_id,
                "perfil_id": perfil_id,
            }
        )
        if self.error is not None:
            raise self.error
        if (institucion_id, estudiante_id, perfil_id) in self.bloqueados:
            raise TitularConflictoError("El padre está bloqueado para ese estudiante.")
        return {
            "institucion_id": institucion_id,
            "estudiante_id": estudiante_id,
            "perfil_id": perfil_id,
            "es_titular": True,
            "estado": "APROBADA",
        }


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    instancia = FakeRedis()
    monkeypatch.setattr(jwt_auth, "_redis", instancia)
    return instancia


@pytest.fixture(autouse=True)
def limpiar_cache_institucion():
    limpiar_cache_institucion_activa()
    yield
    limpiar_cache_institucion_activa()


@pytest.fixture(autouse=True)
def fake_storage():
    almacen = InMemoryObjectStorage()
    set_object_storage(almacen)
    yield almacen
    set_object_storage(None)


@pytest.fixture(autouse=True)
def fake_instituciones_client():
    cliente = InMemoryInstitucionesClient()
    set_instituciones_client(cliente)
    yield cliente
    set_instituciones_client(None)


@pytest.fixture(autouse=True)
def fake_identidades_client():
    cliente = InMemoryIdentidadesClient()
    set_identidades_client(cliente)
    yield cliente
    set_identidades_client(None)


@pytest.fixture(autouse=True)
def fake_cuidadores_client():
    cliente = InMemoryCuidadoresClient()
    set_cuidadores_client(cliente)
    yield cliente
    set_cuidadores_client(None)


@pytest.fixture(autouse=True)
def eventos_publicados(monkeypatch):
    capturados: list[tuple[str, dict]] = []

    def _fake_publicar(cola: str, evento: dict) -> None:
        capturados.append((cola, evento))

    monkeypatch.setattr("shared.event_bus.publicar", _fake_publicar)
    return capturados


_UNSET = object()


def emitir_jwt(
    *,
    sub: str = "10",
    rol: str = "ADMIN_ESCOLAR",
    institucion_id: int | None | object = _UNSET,
    perfil_id: int | None = 100,
    step_up: bool = False,
    token_type: str = "access",
    jti: str | None = None,
) -> tuple[str, str]:
    ahora = int(time.time())
    jti_valor = jti or str(uuid.uuid4())
    vida_segundos = 300 if step_up else 900
    if institucion_id is _UNSET:
        institucion_claim = None if rol == "ADMIN_SISTEMA" else 1
    else:
        institucion_claim = institucion_id
    claims = {
        "sub": sub,
        "rol": rol,
        "institucion_id": institucion_claim,
        "token_type": token_type,
        "jti": jti_valor,
        "iat": ahora,
        "exp": ahora + vida_segundos,
        "step_up": step_up,
    }
    if perfil_id is not None:
        claims["perfil_id"] = str(perfil_id)
    token = jwt.encode(claims, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")
    return token, jti_valor


def generar_png_bytes(width: int = 300, height: int = 300, color=(40, 120, 200)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def generar_jpeg_con_exif_bytes(width: int = 300, height: int = 300) -> bytes:
    img = Image.new("RGB", (width, height), (180, 90, 45))
    exif = Image.Exif()
    exif[0x010F] = "CamaraSecreta"
    exif[0x0110] = "ModeloPrivado"
    exif[0x013B] = "AutorSecreto"
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes(), quality=90)
    return buf.getvalue()
