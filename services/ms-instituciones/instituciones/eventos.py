"""Señales de revocación y sincronización en Redis propias de ms-instituciones."""
import logging
import uuid

from shared import event_bus, jwt_auth
from shared.event_bus import (
    COLA_AUDITORIA,
    VERSION_EVENTO,
    ErrorPublicacionEvento,
    ip_cliente,
    publicar_evento_auditoria,
)

logger = logging.getLogger(__name__)

COLA_REVOCACION_AUTH = "auth.revocaciones"
REDIS_SET_INSTITUCIONES_SUSPENDIDAS = "instituciones_suspendidas"

__all__ = [
    "COLA_AUDITORIA",
    "COLA_REVOCACION_AUTH",
    "REDIS_SET_INSTITUCIONES_SUSPENDIDAS",
    "VERSION_EVENTO",
    "ErrorPublicacionEvento",
    "ip_cliente",
    "publicar_evento_auditoria",
    "publicar_senal_revocacion_institucion",
    "sincronizar_estado_institucion_redis",
]


def publicar_senal_revocacion_institucion(
    *,
    institucion_id: int,
    estado: str,
    accion: str,
    actor_id: int | None,
    motivo: str = "",
    ip_origen: str | None = None,
) -> str:
    """Emite señal obligatoria en `auth.revocaciones` para que ms-auth revoque o rehabilite sesiones."""
    event_id = str(uuid.uuid4())
    evento = {
        "version": VERSION_EVENTO,
        "event_id": event_id,
        "tipo": "institucion.estado",
        "institucion_id": institucion_id,
        "estado": estado,
        "accion": accion,
        "revocar_tokens": estado != "ACTIVA",
        "actor_id": actor_id,
        "motivo": motivo,
        "ip_origen": ip_origen,
    }
    try:
        event_bus.publicar(COLA_REVOCACION_AUTH, evento)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "No se pudo publicar señal obligatoria en %s (institucion_id=%s, accion=%s, event_id=%s).",
            COLA_REVOCACION_AUTH,
            institucion_id,
            accion,
            event_id,
            exc_info=True,
        )
        raise ErrorPublicacionEvento(
            "No se pudo publicar la señal de revocación hacia ms-auth."
        ) from exc
    return event_id


def sincronizar_estado_institucion_redis(
    institucion_id: int,
    estado: str,
    *,
    obligatorio: bool = False,
) -> None:
    """Sincroniza el estado de la institución en Redis para bloqueo inmediato entre servicios."""
    try:
        cliente = jwt_auth._redis
        cliente.set(f"institucion:estado:{institucion_id}", estado)
        if estado == "ACTIVA":
            cliente.srem(REDIS_SET_INSTITUCIONES_SUSPENDIDAS, str(institucion_id))
        else:
            cliente.sadd(REDIS_SET_INSTITUCIONES_SUSPENDIDAS, str(institucion_id))
    except Exception as exc:  # noqa: BLE001
        if obligatorio:
            logger.error(
                "No se pudo sincronizar el estado de la institución %s (%s) en Redis.",
                institucion_id,
                estado,
                exc_info=True,
            )
            raise ErrorPublicacionEvento(
                "No se pudo sincronizar el estado de la institución en Redis."
            ) from exc
        logger.warning(
            "No se pudo sincronizar estado de institución %s (%s) en Redis.",
            institucion_id,
            estado,
            exc_info=True,
        )
