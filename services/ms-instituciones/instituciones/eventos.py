"""Publicación de eventos versionados hacia RabbitMQ (cola `audit.events`)."""
import logging
import uuid

from shared.event_bus import publicar

logger = logging.getLogger(__name__)

COLA_AUDITORIA = "audit.events"
VERSION_EVENTO = "1.0"
_CLAVES_SENSIBLES = frozenset({"contrasena", "password", "token", "secret", "totp_secret"})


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
) -> str:
    """Publica un evento versionado e idempotente en `audit.events` con degradación segura."""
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
    except Exception:  # noqa: BLE001 - degradación segura si RabbitMQ no está disponible en local
        logger.warning(
            "No se pudo publicar evento %s (event_id=%s) en %s; la operación local continuó.",
            tipo,
            event_id,
            COLA_AUDITORIA,
            exc_info=True,
        )
    return event_id
