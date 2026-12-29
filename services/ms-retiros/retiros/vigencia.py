"""Quién emite un pase, y las revocaciones que acaban de llegar.

Una emisión puede empezar con todo en regla y terminar después de una revocación: el consumidor no vería
ese pase y quedaría vivo. Por eso el consumidor deja una marca en Redis y la emisión la mira justo antes
de crear el código. Las dos cosas ocurren con el mismo turno tomado (`emision.tomar_turno`).
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import redis
from django.conf import settings
from rest_framework.exceptions import AuthenticationFailed

from retiros.puertos import ServicioNoDisponible
from shared.drf_jwt import entero_positivo
from shared.jwt_plazos import VIDA_ACCESS_SEGUNDOS, VIDA_STEP_UP_SEGUNDOS
from shared.marcas_pase import VIDA_MARCA
from shared.marcas_pase import anotar_cuenta as _anotar_cuenta
from shared.marcas_pase import cuenta_revocada as _cuenta_revocada

_redis = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=3, socket_connect_timeout=3)


@dataclass(frozen=True)
class Emisor:
    """La cuenta que pide el código y desde cuándo vale su access. Todo sale del JWT."""

    usuario_id: int
    institucion_id: int
    acceso_emitido_en: datetime


def emisor_de(actor) -> Emisor:
    usuario_id = entero_positivo(actor.id)
    if usuario_id is None:
        # Sin la cuenta, bloquearla no alcanzaría a este pase.
        raise AuthenticationFailed("Token inválido")
    # `shared/jwt_auth.py` ya comprobó que la vida del access es exactamente una de estas dos.
    vida = VIDA_STEP_UP_SEGUNDOS if actor.step_up else VIDA_ACCESS_SEGUNDOS
    emitido = datetime.fromtimestamp(actor.exp, UTC) - timedelta(seconds=vida)
    return Emisor(usuario_id, actor.institucion_id, emitido)


def anotar_cuenta(usuario_id: int, institucion_id: int | None, hasta: datetime) -> None:
    """Los access emitidos hasta ese momento ya no emiten. Sin plantel, en ninguno."""
    _pedir_marca(lambda: _anotar_cuenta(_redis, usuario_id, institucion_id, hasta))


def cuenta_revocada(emisor: Emisor) -> bool:
    return _pedir_marca(
        lambda: _cuenta_revocada(_redis, emisor.usuario_id, emisor.institucion_id, emisor.acceso_emitido_en)
    )


def anotar_autorizacion(institucion_id: int, autorizacion_id: int) -> None:
    # Sin fecha: una autorización revocada no vuelve a estar vigente; se crea otra.
    _guardar(_clave_autorizacion(institucion_id, autorizacion_id), "1")


def autorizacion_revocada(institucion_id: int, autorizacion_id: int) -> bool:
    return _pedir("exists", _clave_autorizacion(institucion_id, autorizacion_id)) > 0


def _clave_autorizacion(institucion_id: int, autorizacion_id: int) -> str:
    return f"retiros:autorizacion_revocada:{institucion_id}:{autorizacion_id}"


def _guardar(clave: str, valor: str) -> None:
    _pedir("set", clave, valor.encode(), ex=VIDA_MARCA)


def _pedir_marca(accion):
    try:
        return accion()
    except redis.RedisError as exc:
        raise ServicioNoDisponible("Redis no responde.") from exc


def _pedir(orden: str, *args, **opciones):
    """Falla cerrado: sin Redis no se sabe, y entonces no se emite."""
    try:
        return getattr(_redis, orden)(*args, **opciones)
    except redis.RedisError as exc:
        raise ServicioNoDisponible("Redis no responde.") from exc
