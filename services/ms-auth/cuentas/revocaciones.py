"""Cierra sesiones con los avisos de la cola `auth.revocaciones`.

- `institucion.estado`, de `ms-instituciones`: con `revocar_tokens`, cierra las de ese plantel.
- `membresia.desactivada`, de `ms-identidades`: cierra las de esa cuenta en ese plantel.

El aviso solo cierra. Si se puede volver a ingresar lo decide `instituciones_suspendidas` al emitir
(`tokens.py`): así, un aviso atrasado no deja bloqueado ni abierto un plantel.
"""
import logging

from django.db import transaction

from cuentas import almacen, sesiones
from cuentas.almacen import sin_redis_es_503
from cuentas.auditoria import anotar
from cuentas.models import Usuario
from shared.event_bus import MAX_REINTENTOS

logger = logging.getLogger(__name__)
MAX_ID = 2**63 - 1


class EventoInvalido(ValueError):
    """Le falta un dato o no tiene el formato acordado. Termina en `auth.revocaciones.dlq`."""


def atender(evento: dict) -> None:
    # `consumir` le suma 1 fuera de su `try`: un texto aquí tumbaría el proceso una y otra vez.
    if evento.get("_reintentos", 0) not in range(MAX_REINTENTOS + 1):
        evento["_reintentos"] = MAX_REINTENTOS
    event_id = evento.get("event_id")
    visto = f"revocacion_atendida:{event_id}" if isinstance(event_id, str) and event_id else None
    with sin_redis_es_503():
        if visto and almacen.cliente.exists(visto):
            return
    _aplicar(evento)
    # Al final: si algo falla antes, el reintento vuelve a cerrar todo.
    with sin_redis_es_503():
        if visto:
            almacen.cliente.set(visto, "1", ex=sesiones.VIDA_REFRESH_SEGUNDOS)


def _aplicar(evento: dict) -> None:
    tipo = evento.get("tipo")
    if tipo == "autorizacion.revocada":
        # El contrato la permite en esta cola, pero no afecta a ninguna sesión.
        return
    if tipo not in ("institucion.estado", "membresia.desactivada"):
        raise EventoInvalido("tipo")
    institucion_id = _id(evento, "institucion_id")
    if tipo == "membresia.desactivada":
        cuentas, motivo = [_id(evento, "usuario_id")], "membresia_desactivada"
    else:
        revocar = evento.get("revocar_tokens")
        if not isinstance(revocar, bool):
            raise EventoInvalido("revocar_tokens")
        cuentas, motivo = sesiones.cuentas_de_plantel(institucion_id) if revocar else [], "plantel_suspendido"
    actor_id = evento.get("actor_id") if _es_id(evento.get("actor_id")) else None
    cerradas = sum(_cerrar(cuenta, institucion_id, motivo, actor_id) for cuenta in cuentas)
    logger.info("%s plantel=%s cuentas_cerradas=%s", tipo, institucion_id, cerradas)


def _cerrar(usuario_id: int, institucion_id: int, motivo: str, actor_id: int | None) -> bool:
    with transaction.atomic():
        # Espera a que termine un ingreso o una renovación en curso, para ver también sus tokens.
        Usuario.objects.select_for_update().filter(pk=usuario_id).first()
        abiertos = sesiones.vigentes_en_plantel(usuario_id, institucion_id)
        if abiertos:
            sesiones.revocar(usuario_id, abiertos)
            anotar("cuenta.sesiones_cerradas", usuario_id, motivo=motivo, actor_id=actor_id)
    return bool(abiertos)


def _id(evento: dict, campo: str) -> int:
    if not _es_id(evento.get(campo)):
        raise EventoInvalido(campo)
    return evento[campo]


def _es_id(valor) -> bool:
    # bool es subclase de int: True no es un id.
    return type(valor) is int and 0 < valor <= MAX_ID
