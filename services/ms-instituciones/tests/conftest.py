"""Fixtures compartidas para las pruebas aisladas de ms-instituciones."""
import time
import uuid

import jwt
import pytest
from django.conf import settings

from instituciones.services import set_provisionador_cuenta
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

    def clear(self) -> None:
        self._sets.clear()
        self._values.clear()


class InMemoryProvisionadorCuenta:
    """Provisionador en memoria para pruebas aisladas sin ms-auth HTTP real."""

    def __init__(self) -> None:
        self.registros: dict[int, dict] = {}
        self._seq = 100

    def registrar_postulante(self, *, institucion, admin_escolar: dict) -> int:
        assert "contrasena" not in admin_escolar
        assert admin_escolar["contrasena_temporal"] is False
        assert admin_escolar["password_hash"].startswith("argon2$argon2id$")
        self._seq += 1
        uid = self._seq
        self.registros[institucion.pk] = {
            "usuario_id": uid,
            "correo": admin_escolar["correo"],
            "cedula": admin_escolar["cedula"],
            "password_hash": admin_escolar["password_hash"],
            "contrasena_temporal": admin_escolar["contrasena_temporal"],
            "estado": "PENDIENTE",
        }
        return uid

    def activar_postulante(self, *, institucion) -> None:
        registro = self.registros.get(institucion.pk)
        assert registro is not None, "La institución no tiene cuenta postulante registrada."
        assert registro["usuario_id"] == institucion.creada_por_id
        registro["estado"] = "ACTIVA"


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    instancia = FakeRedis()
    monkeypatch.setattr(jwt_auth, "_redis", instancia)
    return instancia


@pytest.fixture(autouse=True)
def eventos_publicados(monkeypatch):
    capturados: list[tuple[str, dict]] = []

    def _fake_publicar(cola: str, evento: dict) -> None:
        capturados.append((cola, evento))

    monkeypatch.setattr("instituciones.eventos.publicar", _fake_publicar)
    return capturados


@pytest.fixture(autouse=True)
def provisionador_en_memoria():
    provisionador = InMemoryProvisionadorCuenta()
    set_provisionador_cuenta(provisionador)
    yield provisionador
    set_provisionador_cuenta(None)


def emitir_jwt(
    *,
    sub: str = "1",
    rol: str = "ADMIN_SISTEMA",
    institucion_id: int | None = None,
    perfil_id: int = 10,
    step_up: bool = False,
    token_type: str = "access",
    jti: str | None = None,
) -> tuple[str, str]:
    ahora = int(time.time())
    jti_valor = jti or str(uuid.uuid4())
    claims = {
        "sub": sub,
        "perfil_id": str(perfil_id),
        "rol": rol,
        "institucion_id": institucion_id,
        "token_type": token_type,
        "jti": jti_valor,
        "iat": ahora,
        "exp": ahora + 900,
        "step_up": step_up,
    }
    token = jwt.encode(claims, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")
    return token, jti_valor
