"""La presencia (core/consumers.py, core/services.usuarios_conectados) usa Redis real.
En este entorno de pruebas no hay Redis, y un intento de conexión rechazada tarda ~2s
en esta máquina (ver investigación en el PR) — demasiado para los timeouts de
WebsocketCommunicator. Se reemplaza por un Redis en memoria, async y sync, ambos
mínimos: solo los comandos que de verdad se usan (hash + set)."""
import redis as redis_sync
import redis.asyncio as redis_async
import pytest


# Compartido entre FakeAsyncRedis (consumer) y FakeSyncRedis (servicio REST síncrono):
# ambos deben ver el mismo set de "quién está conectado", igual que un Redis real.
_hashes: dict = {}
_sets: dict = {}
_claves: dict = {}


class _FakeRedisBase:
    def _hash(self, clave):
        return _hashes.setdefault(clave, {})

    def _set(self, clave):
        return _sets.setdefault(clave, set())


class FakeAsyncRedis(_FakeRedisBase):
    async def hset(self, clave, campo, valor):
        self._hash(clave)[campo] = valor

    async def expire(self, clave, ttl):
        pass

    async def hdel(self, clave, campo):
        self._hash(clave).pop(campo, None)

    async def hlen(self, clave):
        return len(self._hash(clave))

    async def sadd(self, clave, valor):
        self._set(clave).add(valor)

    async def srem(self, clave, valor):
        self._set(clave).discard(valor)

    async def aclose(self):
        pass


class FakeSyncRedis(_FakeRedisBase):
    def smembers(self, clave):
        return {str(v) for v in self._set(clave)}

    def sismember(self, clave, valor):
        return valor in self._set(clave)

    def exists(self, clave):
        return 1 if clave in _claves else 0

    def set(self, clave, valor, ex=None):
        _claves[clave] = valor

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    _hashes.clear()
    _sets.clear()
    _claves.clear()
    monkeypatch.setattr(redis_async, "from_url", lambda *a, **k: FakeAsyncRedis())
    monkeypatch.setattr(redis_sync.Redis, "from_url", staticmethod(lambda *a, **k: FakeSyncRedis()))
