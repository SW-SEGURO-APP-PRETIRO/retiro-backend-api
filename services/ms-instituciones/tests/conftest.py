"""Fixtures compartidas para las pruebas aisladas de ms-instituciones."""
import time
import uuid

import jwt
import pytest
from django.conf import settings

from instituciones.services import NoOpProvisionadorCuenta, set_provisionador_cuenta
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
def eventos_publicados(monkeypatch):
    capturados: list[tuple[str, dict]] = []

    def _fake_publicar(cola: str, evento: dict) -> None:
        capturados.append((cola, evento))

    monkeypatch.setattr("instituciones.eventos.publicar", _fake_publicar)
    return capturados


@pytest.fixture(autouse=True)
def reset_provisionador():
    set_provisionador_cuenta(NoOpProvisionadorCuenta())
    yield
    set_provisionador_cuenta(NoOpProvisionadorCuenta())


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
