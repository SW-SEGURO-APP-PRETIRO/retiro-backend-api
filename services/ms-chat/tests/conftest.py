"""Redis en memoria, con los comandos que usa el servicio, y un ms-identidades de mentira."""
import time
import uuid

import jwt
import pytest
import redis
from django.conf import settings
from rest_framework.test import APIClient

from chat import identidades, presencia, salas
from shared import jwt_auth


class RedisFalso:
    def __init__(self):
        self.claves, self.ordenados, self.caido = set(), {}, False

    def _responder(self):
        if self.caido:
            raise redis.ConnectionError("Redis caído")

    def exists(self, clave):
        self._responder()
        return int(clave in self.claves)

    def zrangebyscore(self, clave, desde, _hasta):
        self._responder()
        return [miembro for miembro, puntaje in self.ordenados.get(clave, {}).items() if puntaje >= desde]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


class RedisFalsoAsync:
    def __init__(self, base):
        self.base = base

    async def zrangebyscore(self, *args):
        return self.base.zrangebyscore(*args)

    async def zadd(self, clave, miembros):
        self.base._responder()
        self.base.ordenados.setdefault(clave, {}).update(miembros)

    async def zrem(self, clave, miembro):
        self.base._responder()
        self.base.ordenados.get(clave, {}).pop(miembro, None)

    async def zremrangebyscore(self, clave, _desde, hasta):
        vivos = {m: p for m, p in self.base.ordenados.get(clave, {}).items() if p > hasta}
        self.base.ordenados[clave] = vivos

    async def expire(self, *_):
        return True

    async def aclose(self):
        return None


@pytest.fixture(autouse=True)
def redis_falso(monkeypatch):
    base = RedisFalso()
    monkeypatch.setattr(jwt_auth, "_redis", base)
    monkeypatch.setattr(presencia, "cliente_async", lambda: RedisFalsoAsync(base))
    monkeypatch.setattr(redis.Redis, "from_url", staticmethod(lambda *a, **k: base))
    return base


@pytest.fixture(autouse=True)
def plantel_de(monkeypatch):
    """Plantel de cada cuenta. Quien no esté aquí no existe para ms-identidades."""
    cuentas = {1: 4, 2: 4, 3: 4, 9: 7}
    monkeypatch.setattr(salas, "pertenece_al_plantel", lambda cuenta, plantel: cuentas.get(cuenta) == plantel)
    identidades.cortacircuito.close()
    return cuentas


def access(usuario_id=1, institucion_id=4, rol="PADRE", **cambios) -> str:
    ahora = int(time.time())
    claims = {
        "sub": str(usuario_id),
        "perfil_id": str(usuario_id + 100),
        "rol": rol,
        "institucion_id": institucion_id,
        "token_type": "access",
        "jti": str(uuid.uuid4()),
        "iat": ahora,
        "exp": ahora + 900,
        "step_up": False,
        **cambios,
    }
    return jwt.encode(claims, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")


def access_admin_sistema() -> str:
    return access(50, None, "ADMIN_SISTEMA")


def cliente(token: str | None = None) -> APIClient:
    api = APIClient()
    if token:
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api
