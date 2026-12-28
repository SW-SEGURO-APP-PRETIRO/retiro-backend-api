"""Qué pasó con cada cuenta: una línea en el log y un evento para la bitácora de `ms-auditoria`.

El evento viaja por la cola `audit.events` y termina en la tabla `EventoAuditoria` de `db_auditoria`.
Nunca se anota un correo, una clave, un código ni un token: la cuenta va por su id.
"""
import ipaddress
import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar

from django.db import transaction

from shared.event_bus import ip_cliente, publicar_evento_auditoria

logger = logging.getLogger(__name__)
_ejecutor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="auditoria")
_ip: ContextVar[str | None] = ContextVar("ip_origen", default=None)

# Evento global: `ms-auditoria` muestra al administrador del sistema los técnicos de la institución 0.
GLOBAL = 0


class IpOrigen:
    """Middleware: recuerda la IP de la petición para no pasarla por cada función."""

    def __init__(self, siguiente):
        self._siguiente = siguiente

    def __call__(self, request):
        marca = _ip.set(_ip_valida(request))
        try:
            return self._siguiente(request)
        finally:
            _ip.reset(marca)


def ip_actual() -> str | None:
    """La IP de la petición en curso, para enviarla a otro servicio que también audita."""
    return _ip.get()


def anotar(
    tipo: str, usuario_id: int | None, *, fallo: bool = False, motivo: str = "", actor_id: int | None = None
) -> None:
    """En `auth.*` actúa la propia cuenta; en `cuenta.*`, `actor_id` o, sin él, otro servicio.

    Dentro de una transacción espera al commit: si se deshace, no se anota.
    """
    resultado = "FALLO" if fallo else "EXITO"
    evento = {
        "institucion_id": GLOBAL,
        "categoria": "TECNICA",
        "tipo": tipo,
        "actor_id": usuario_id if tipo.startswith("auth.") else actor_id,
        "ip_origen": _ip.get(),
        "resultado": resultado,
        "detalle": {"usuario_id": usuario_id, "motivo": motivo},
    }

    def registrar():
        logger.log(
            logging.WARNING if fallo else logging.INFO,
            "%s resultado=%s cuenta=%s motivo=%s ip=%s", tipo, resultado, usuario_id, motivo or "-", evento["ip_origen"],
        )
        en_segundo_plano(evento)

    transaction.on_commit(registrar)


def en_segundo_plano(evento: dict) -> None:
    """Un RabbitMQ lento o caído no demora el ingreso. El fallo queda en el log (`shared/event_bus.py`)."""
    _ejecutor.submit(publicar_evento_auditoria, **evento)


def _ip_valida(request) -> str | None:
    # La cabecera la escribe el cliente: un texto cualquiera haría fallar el guardado del evento.
    try:
        return str(ipaddress.ip_address(ip_cliente(request) or ""))
    except ValueError:
        return None
