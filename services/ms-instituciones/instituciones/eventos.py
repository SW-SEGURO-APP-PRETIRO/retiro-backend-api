"""Publicación de eventos versionados hacia RabbitMQ y sincronización de estado en Redis."""
import logging
import uuid

from shared import jwt_auth
from shared.event_bus import publicar

logger = logging.getLogger(__name__)

COLA_AUDITORIA = "audit.events"
COLA_REVOCACION_AUTH = "auth.revocaciones"
REDIS_SET_INSTITUCIONES_SUSPENDIDAS = "instituciones_suspendidas"
VERSION_EVENTO = "1.0"
_CLAVES_SENSIBLES = frozenset({"contrasena", "password", "token", "secret", "totp_secret"})


class ErrorPublicacionEvento(RuntimeError):
    """Error al publicar un evento obligatorio en el bus o sincronizar estado en Redis."""


def ip_cliente(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    remote = request.META.get("REMOTE_ADDR")
    return str(remote).strip()[:45] if remote else None


def _sanitizar_detalle(detalle: dict | None) -> dict:
    if not detalle:
        return {}
    return {
        clave: valor
        for clave, valor in detalle.items()
        if str(clave).lower() not in _CLAVES_SENSIBLES
    }


def publicar_evento_auditoria(
    *,
    institucion_id: int,
    categoria: str,
    tipo: str,
    actor_id: int | None,
    ip_origen: str | None = None,
    resultado: str = "EXITO",
    detalle: dict | None = None,
    obligatorio: bool = False,
) -> str:
    """Publica un evento versionado e idempotente en `audit.events`."""
    event_id = str(uuid.uuid4())
    detalle_limpio = _sanitizar_detalle(detalle)
    evento = {
        "version": VERSION_EVENTO,
        "event_id": event_id,
        "institucion_id": institucion_id,
        "categoria": categoria,
        "tipo": tipo,
        "actor_id": actor_id,
        "ip_origen": ip_origen,
        "resultado": resultado,
        "detalle": {
            "version": VERSION_EVENTO,
            "event_id": event_id,
            **detalle_limpio,
        },
    }
    try:
        publicar(COLA_AUDITORIA, evento)
    except Exception as exc:  # noqa: BLE001
        if obligatorio:
            logger.error(
                "No se pudo publicar evento obligatorio %s (event_id=%s) en %s.",
                tipo,
                event_id,
                COLA_AUDITORIA,
                exc_info=True,
            )
            raise ErrorPublicacionEvento(
                "No se pudo publicar el evento obligatorio de auditoría."
            ) from exc
        logger.warning(
            "No se pudo publicar evento %s (event_id=%s) en %s; la operación local continuó.",
            tipo,
            event_id,
            COLA_AUDITORIA,
            exc_info=True,
        )
    return event_id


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
        publicar(COLA_REVOCACION_AUTH, evento)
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
