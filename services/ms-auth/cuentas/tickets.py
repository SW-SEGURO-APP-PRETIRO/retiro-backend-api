"""Tickets opacos de un solo uso, en Redis. No son JWT y no sirven como Bearer."""
import hashlib
import json
import secrets

import redis
from django.conf import settings

from cuentas.errores import TicketInvalido

VIDA_TICKET_SEGUNDOS = 900
CAMBIO = "cambio"
ENROLAMIENTO = "enrolamiento"
CONFIRMACION = "confirmacion"

_redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)


def emitir(tipo: str, usuario_id: int) -> str:
    ticket = secrets.token_urlsafe(32)
    _redis.set(_clave(ticket), json.dumps([tipo, usuario_id]), ex=VIDA_TICKET_SEGUNDOS)
    return ticket


def leer(tipo: str, ticket: str) -> int:
    """Devuelve el `usuario_id` sin consumir el ticket."""
    return _comprobar(tipo, _redis.get(_clave(ticket)))


def consumir(tipo: str, ticket: str) -> int:
    """Lo lee y lo borra en un solo paso: dos peticiones a la vez no lo usan las dos."""
    return _comprobar(tipo, _redis.getdel(_clave(ticket)))


def _comprobar(tipo: str, guardado: str | None) -> int:
    guardado_tipo, usuario_id = json.loads(guardado) if guardado else (None, None)
    if guardado_tipo != tipo:
        raise TicketInvalido
    return usuario_id


def _clave(ticket: str) -> str:
    # Quien lea Redis no obtiene el ticket.
    return f"ticket:{hashlib.sha256(ticket.encode()).hexdigest()}"
