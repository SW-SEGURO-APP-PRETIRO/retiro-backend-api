"""Rechazos en puerta: evento para la bitácora y alertas a los administradores.

Todo sale en segundo plano: un RabbitMQ lento o caído no demora la puerta ni cambia el resultado.
Nunca se envía el código, su hash ni nombres.
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import redis

from retiros import antirrepeticion
from shared.event_bus import COLA_ALERTAS, publicar, publicar_evento_auditoria

logger = logging.getLogger(__name__)
_ejecutor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="avisos")

COLEGIO = ("ADMIN_ESCOLAR",)
COLEGIO_Y_SISTEMA = ("ADMIN_ESCOLAR", "ADMIN_SISTEMA")
# Rechazos en la misma puerta que disparan una alerta -> quién la recibe.
UMBRALES = {3: COLEGIO, 5: COLEGIO_Y_SISTEMA}


def auditar_rechazo(
    *, institucion_id: int, motivo: str, puerta_id: int, guardia_perfil_id: int | None, pase_id: int | None,
    ip_origen: str | None, alterado: bool,
) -> None:
    """Sin `actor_id`: el guardia no hizo nada malo y va en el detalle.

    ms-auditoria alerta cuando un mismo actor junta tres FALLO en 5 minutos. Con el guardia como
    actor, lo señalaría a él y contaría también los vencidos.
    """
    _ejecutor.submit(
        publicar_evento_auditoria,
        institucion_id=institucion_id,
        # La técnica la lee el administrador del sistema; la operativa, el del colegio.
        categoria="TECNICA" if alterado else "OPERATIVA",
        tipo="qr.firma_invalida" if alterado else "qr.rechazado",
        actor_id=None,
        ip_origen=ip_origen,
        resultado="FALLO",
        detalle={
            "motivo": motivo, "puerta_id": puerta_id, "guardia_perfil_id": guardia_perfil_id, "pase_id": pase_id,
        },
    )


def contar_y_alertar(*, institucion_id: int, puerta_id: int, ahora: datetime) -> None:
    """Avisa justo al llegar a 3 y a 5; los siguientes no repiten la alerta."""
    try:
        cuenta = antirrepeticion.contar_rechazo(institucion_id=institucion_id, puerta_id=puerta_id, ahora=ahora)
    except redis.RedisError:
        # El código ya está rechazado. Se pierde la cuenta, no la defensa.
        logger.exception("No se pudo contar el rechazo: institucion_id=%s puerta_id=%s", institucion_id, puerta_id)
        return
    destinos = UMBRALES.get(cuenta)
    if destinos:
        _alertar(
            institucion_id, puerta_id, ahora, destinos,
            f"{cuenta} códigos QR inválidos o repetidos en la misma puerta en los últimos 10 minutos",
        )


def alertar_alteracion(*, institucion_id: int, puerta_id: int, ahora: datetime) -> None:
    """Un pase cambiado en la base avisa desde el primero, sin esperar a tres (FDP_SDI.2)."""
    _alertar(
        institucion_id, puerta_id, ahora, COLEGIO_Y_SISTEMA,
        "Se presentó un pase QR que fue modificado en la base de datos",
    )


def _alertar(institucion_id: int, puerta_id: int, ahora: datetime, destinos: tuple[str, ...], motivo: str) -> None:
    logger.warning(
        "Alerta de QR: institucion_id=%s puerta_id=%s destinos=%s motivo=%s",
        institucion_id, puerta_id, ",".join(destinos), motivo,
    )
    _ejecutor.submit(
        _publicar,
        {
            "institucion_id": institucion_id,
            "actor_id": None,
            "motivo": motivo,
            "fecha": ahora.isoformat(),
            "puerta_id": puerta_id,
            # Roles que deben recibirla. Filtrar por este campo le toca a ms-notificaciones.
            "destinos": list(destinos),
        },
    )


def _publicar(alerta: dict) -> None:
    try:
        publicar(COLA_ALERTAS, alerta)
    except Exception:  # noqa: BLE001 - corre en otro hilo: sin esto el fallo se perdería en silencio
        logger.exception("No se pudo publicar la alerta de QR: puerta_id=%s", alerta["puerta_id"])
