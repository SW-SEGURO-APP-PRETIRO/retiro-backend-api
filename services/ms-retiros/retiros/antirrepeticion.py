"""Lo que el consumo guarda en Redis: la marca de código usado y la cuenta de rechazos por puerta.

La base es la que decide si un pase ya se usó. La marca es una segunda prueba: si alguien repone por
SQL la fila de antes del consumo, con su firma original, la firma no lo nota y la marca sí.
"""
import math
import uuid
from datetime import date, datetime, timedelta

import redis
from django.conf import settings

from retiros.models import PaseQR
from retiros.puertos import ServicioNoDisponible

VENTANA = timedelta(minutes=10)

_redis = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=3, socket_connect_timeout=3)


def esta_marcado(pase: PaseQR, dia: date) -> bool:
    """Falla cerrado: sin Redis no se sabe, y entonces no se consume."""
    try:
        return bool(_redis.exists(_clave(pase, dia)))
    except redis.RedisError as exc:
        raise ServicioNoDisponible("Redis no responde.") from exc


def marcar(pase: PaseQR, dia: date, *, ahora: datetime, vence: datetime) -> None:
    """Se llama después de confirmar en la base: una marca nunca se adelanta a un consumo real.

    Dura lo que le quedaba al código. Después ya lo rechaza su vencimiento.
    """
    _redis.set(_clave(pase, dia), "1", ex=max(1, math.ceil((vence - ahora).total_seconds())))


def contar_rechazo(*, institucion_id: int, puerta_id: int, ahora: datetime) -> int:
    """Suma un inválido o repetido y devuelve cuántos van en esa puerta en los últimos 10 minutos."""
    clave = f"retiros:qr_rechazados:{institucion_id}:{puerta_id}"
    # MULTI: de dos rechazos simultáneos, solo uno ve el número que dispara la alerta.
    with _redis.pipeline(transaction=True) as lote:
        lote.zremrangebyscore(clave, "-inf", (ahora - VENTANA).timestamp())
        lote.zadd(clave, {uuid.uuid4().hex: ahora.timestamp()})
        lote.zcard(clave)
        lote.expire(clave, int(VENTANA.total_seconds()))
        return lote.execute()[2]


def _clave(pase: PaseQR, dia: date) -> str:
    # El estático se marca por día: mañana vuelve a servir.
    sufijo = f":{dia.isoformat()}" if pase.tipo == PaseQR.Tipo.ESTATICO else ""
    return f"retiros:qr_consumido:{pase.pk}{sufijo}"
