"""Tickets opacos de un solo uso, en Redis. No son JWT y no sirven como Bearer."""
import hashlib
import json
import secrets

from cuentas import almacen
from cuentas.almacen import sin_redis_es_503
from cuentas.errores import TicketInvalido

VIDA_TICKET_SEGUNDOS = 900
CAMBIO = "cambio"
ENROLAMIENTO = "enrolamiento"
CONFIRMACION = "confirmacion"

def emitir(tipo: str, usuario_id: int) -> str:
    ticket = secrets.token_urlsafe(32)
    with sin_redis_es_503():
        almacen.cliente.set(_clave(ticket), json.dumps([tipo, usuario_id]), ex=VIDA_TICKET_SEGUNDOS)
    return ticket


def leer(tipo: str, ticket: str) -> int:
    """Devuelve el `usuario_id` sin consumir el ticket."""
    with sin_redis_es_503():
        guardado = almacen.cliente.get(_clave(ticket))
    return _comprobar(tipo, guardado)


def consumir(tipo: str, ticket: str) -> int:
    """Lo lee y lo borra en un solo paso: dos peticiones a la vez no lo usan las dos."""
    with sin_redis_es_503():
        guardado = almacen.cliente.getdel(_clave(ticket))
    return _comprobar(tipo, guardado)


def _comprobar(tipo: str, guardado: str | None) -> int:
    guardado_tipo, usuario_id = json.loads(guardado) if guardado else (None, None)
    if guardado_tipo != tipo:
        raise TicketInvalido
    return usuario_id


def _clave(ticket: str) -> str:
    # Quien lea Redis no obtiene el ticket.
    return f"ticket:{hashlib.sha256(ticket.encode()).hexdigest()}"
