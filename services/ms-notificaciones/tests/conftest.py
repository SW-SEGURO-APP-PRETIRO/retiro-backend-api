"""La revocación del access se consulta en Redis. Aquí se reemplaza por uno en memoria:
en este entorno no hay Redis, y una conexión rechazada tarda más que los plazos de
WebsocketCommunicator."""
import pytest
import redis

_claves: dict = {}


class FakeRedis:
    def exists(self, clave):
        return 1 if clave in _claves else 0

    def set(self, clave, valor, ex=None):
        _claves[clave] = valor


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    _claves.clear()
    monkeypatch.setattr(redis.Redis, "from_url", staticmethod(lambda *a, **k: FakeRedis()))
