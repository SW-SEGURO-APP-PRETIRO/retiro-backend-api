"""Push a Firebase Cloud Messaging (HU-25, FDP_ETC.2): según el documento de
arquitectura, el padre recibe la alerta por WebSocket si tiene la app abierta, y por
push de FCM en caso contrario (celular bloqueado, app cerrada).

El proyecto de Firebase todavía no existe (tarea de equipo, pendiente de credenciales
reales), así que esto funciona igual que Redis/RabbitMQ en el resto del servicio: sin
`FCM_CREDENTIALS_PATH` configurado, simplemente no envía nada y lo registra en el log,
sin romper la creación de la notificación (que ya quedó guardada en la base).
"""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

_app = None
_intentado = False


def _get_app():
    global _app, _intentado
    if _intentado:
        return _app
    _intentado = True

    cred_path = getattr(settings, "FCM_CREDENTIALS_PATH", None)
    if not cred_path:
        logger.info("FCM_CREDENTIALS_PATH no configurado: los push de FCM quedan deshabilitados.")
        return None
    try:
        import firebase_admin
        from firebase_admin import credentials

        _app = firebase_admin.initialize_app(credentials.Certificate(cred_path))
    except Exception:  # noqa: BLE001 - sin Firebase, el resto del servicio sigue funcionando
        logger.exception("No se pudo inicializar Firebase; los push de FCM quedan deshabilitados.")
        _app = None
    return _app


def enviar_push(token: str, titulo: str, cuerpo: str, data: dict | None = None) -> bool:
    """Envía un push a un token de dispositivo. No lanza: si falla, solo registra
    el error (la notificación ya está guardada y disponible por WebSocket/REST)."""
    app = _get_app()
    if app is None:
        return False
    try:
        from firebase_admin import messaging

        mensaje = messaging.Message(
            notification=messaging.Notification(title=titulo, body=cuerpo),
            data={k: str(v) for k, v in (data or {}).items()},
            token=token,
        )
        messaging.send(mensaje, app=app)
        return True
    except Exception:  # noqa: BLE001
        logger.exception("No se pudo enviar el push de FCM (token=%s).", token)
        return False
