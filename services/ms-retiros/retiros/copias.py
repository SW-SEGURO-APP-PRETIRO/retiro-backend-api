"""Copia cifrada del código estático, para volver a mostrar el mismo cada día.

La base solo guarda el hash, que no permite recuperar el código. La copia vive en Redis, cifrada,
y se borra sola cuando vence el pase. Si Redis la pierde, el código ya compartido sigue valiendo:
se valida contra el hash. Lo único que se pierde es poder mostrarlo otra vez.
"""
import math
from datetime import datetime

import redis
from django.conf import settings

from retiros import tokens
from retiros.models import PaseQR
from retiros.puertos import ServicioNoDisponible

_redis = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=3, socket_connect_timeout=3)


def guardar(pase: PaseQR, token: str, ahora: datetime) -> None:
    segundos = max(1, math.ceil((pase.expira_en - ahora).total_seconds()))
    try:
        _redis.set(_clave(pase), tokens.cifrar(token), ex=segundos)
    except redis.RedisError as exc:
        raise ServicioNoDisponible("Redis no responde.") from exc


def leer(pase: PaseQR) -> str | None:
    """El código, o None si no hay copia o no corresponde a este pase."""
    try:
        cifrado = _redis.get(_clave(pase))
    except redis.RedisError as exc:
        raise ServicioNoDisponible("Redis no responde.") from exc
    token = tokens.descifrar(cifrado) if cifrado else None
    return token if token and tokens.hash_token(token) == pase.hash_token else None


def _clave(pase: PaseQR) -> str:
    return f"retiros:qr_estatico:{pase.pk}"
