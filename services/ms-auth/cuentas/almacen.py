"""Conexión a Redis, donde viven los tickets y las sesiones. Sin Redis se responde 503."""
from contextlib import contextmanager

import redis
from django.conf import settings

from cuentas.errores import ServicioNoDisponible

cliente = redis.Redis.from_url(
    settings.REDIS_URL, decode_responses=True, socket_connect_timeout=1, socket_timeout=2
)


@contextmanager
def sin_redis_es_503():
    try:
        yield
    except redis.RedisError as exc:
        raise ServicioNoDisponible from exc
