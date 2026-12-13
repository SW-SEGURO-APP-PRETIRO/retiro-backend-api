"""Fixtures compartidas para las pruebas aisladas de ms-estudiantes."""
from io import BytesIO
import time
import uuid

import jwt
import pytest
from django.conf import settings
from PIL import Image

from estudiantes.storage import InMemoryObjectStorage, set_object_storage
from shared import jwt_auth


class FakeRedis:
    def __init__(self) -> None:
        self._sets: dict[str, set[str]] = {}

    def sadd(self, clave: str, valor: str) -> None:
        self._sets.setdefault(clave, set()).add(valor)

    def sismember(self, clave: str, valor: str) -> bool:
        return valor in self._sets.get(clave, set())

    def clear(self) -> None:
        self._sets.clear()


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    instancia = FakeRedis()
    monkeypatch.setattr(jwt_auth, "_redis", instancia)
    return instancia


@pytest.fixture(autouse=True)
def fake_storage():
    almacen = InMemoryObjectStorage()
    set_object_storage(almacen)
    yield almacen
    set_object_storage(None)


@pytest.fixture(autouse=True)
def eventos_publicados(monkeypatch):
    capturados: list[tuple[str, dict]] = []

    def _fake_publicar(cola: str, evento: dict) -> None:
        capturados.append((cola, evento))

    monkeypatch.setattr("estudiantes.eventos.publicar", _fake_publicar)
    return capturados


def emitir_jwt(
    *,
    sub: str = "10",
    rol: str = "ADMIN_ESCOLAR",
    institucion_id: int | None = 1,
    perfil_id: int | None = 100,
    step_up: bool = False,
    token_type: str = "access",
    jti: str | None = None,
) -> tuple[str, str]:
    ahora = int(time.time())
    jti_valor = jti or str(uuid.uuid4())
    claims = {
        "sub": sub,
        "rol": rol,
        "institucion_id": institucion_id,
        "token_type": token_type,
        "jti": jti_valor,
        "iat": ahora,
        "exp": ahora + 900,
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
