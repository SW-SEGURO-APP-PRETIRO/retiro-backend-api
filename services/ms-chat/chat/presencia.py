"""Quién está conectado, en un conjunto ordenado de Redis por plantel.

Cada pestaña es un miembro `<usuario_id>:<canal>` y su puntaje es la hora en que deja de contar. Si el
proceso muere sin despedirse, la pestaña sale sola de la lista al pasar ese plazo.
"""
import time

import redis
import redis.asyncio as redis_async
from django.conf import settings

VIGENCIA_SEGUNDOS = 90
RENOVACION_SEGUNDOS = 30
_OPCIONES = {"decode_responses": True, "socket_timeout": 2, "socket_connect_timeout": 2}


def _clave(institucion_id: int) -> str:
    return f"chat_presencia:{institucion_id}"


def _cuentas(miembros) -> set[int]:
    return {int(miembro.split(":", 1)[0]) for miembro in miembros}


async def _vigentes(cliente, institucion_id: int) -> set[int]:
    return _cuentas(await cliente.zrangebyscore(_clave(institucion_id), time.time(), "+inf"))


def cliente_async():
    return redis_async.from_url(settings.REDIS_URL, **_OPCIONES)


async def anotar(cliente, institucion_id: int, usuario_id: int, canal: str) -> bool:
    """Registra o renueva la pestaña. True si la cuenta no tenía ninguna."""
    clave = _clave(institucion_id)
    estaba = usuario_id in await _vigentes(cliente, institucion_id)
    await cliente.zadd(clave, {f"{usuario_id}:{canal}": time.time() + VIGENCIA_SEGUNDOS})
    await cliente.zremrangebyscore(clave, "-inf", time.time())
    await cliente.expire(clave, VIGENCIA_SEGUNDOS)
    return not estaba


async def quitar(cliente, institucion_id: int, usuario_id: int, canal: str) -> bool:
    """Borra la pestaña. True si era la última de la cuenta."""
    await cliente.zrem(_clave(institucion_id), f"{usuario_id}:{canal}")
    return usuario_id not in await _vigentes(cliente, institucion_id)


def conectados(institucion_id: int) -> list[int]:
    """Lanza redis.RedisError si no se puede consultar."""
    with redis.Redis.from_url(settings.REDIS_URL, **_OPCIONES) as cliente:
        return sorted(_cuentas(cliente.zrangebyscore(_clave(institucion_id), time.time(), "+inf")))
