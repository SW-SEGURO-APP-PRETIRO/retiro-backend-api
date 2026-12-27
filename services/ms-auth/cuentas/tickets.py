"""Tickets opacos de un solo uso, en Redis. No son JWT y no sirven como Bearer.

Cada uno guarda la huella de la clave vigente al emitirlo. Si la clave cambia, el ticket deja de
servir: quien ingresó con una clave robada no puede enrolar su propio TOTP después de que su dueño
la recupere.
"""
import hashlib
import json
import secrets
from typing import NamedTuple

from cuentas import almacen
from cuentas.almacen import sin_redis_es_503
from cuentas.errores import TicketInvalido
from cuentas.models import Usuario

VIDA_TICKET_SEGUNDOS = 900
CAMBIO = "cambio"
ENROLAMIENTO = "enrolamiento"
CONFIRMACION = "confirmacion"


class Leido(NamedTuple):
    usuario_id: int
    huella: str


def huella(usuario: Usuario) -> str:
    """SHA-256 del hash Argon2id: cambia con la clave y no permite obtenerla."""
    return hashlib.sha256(usuario.password_hash.encode()).hexdigest()


def emitir(tipo: str, usuario: Usuario) -> str:
    ticket = secrets.token_urlsafe(32)
    with sin_redis_es_503():
        almacen.cliente.set(_clave(ticket), json.dumps([tipo, usuario.pk, huella(usuario)]), ex=VIDA_TICKET_SEGUNDOS)
    return ticket


def leer(tipo: str, ticket: str) -> Leido:
    """Lo lee sin consumirlo. La huella se compara aparte, con la cuenta bloqueada."""
    with sin_redis_es_503():
        guardado = almacen.cliente.get(_clave(ticket))
    return _comprobar(tipo, guardado)


def consumir(tipo: str, ticket: str) -> Leido:
    """Lo lee y lo borra en un solo paso: dos peticiones a la vez no lo usan las dos."""
    with sin_redis_es_503():
        guardado = almacen.cliente.getdel(_clave(ticket))
    return _comprobar(tipo, guardado)


def _comprobar(tipo: str, guardado: str | None) -> Leido:
    guardado_tipo, *datos = json.loads(guardado) if guardado else (None,)
    # Un ticket de la versión anterior no trae huella: vence solo en 15 minutos.
    if guardado_tipo != tipo or len(datos) != 2:
        raise TicketInvalido
    return Leido(*datos)


def _clave(ticket: str) -> str:
    # Quien lea Redis no obtiene el ticket.
    return f"ticket:{hashlib.sha256(ticket.encode()).hexdigest()}"
