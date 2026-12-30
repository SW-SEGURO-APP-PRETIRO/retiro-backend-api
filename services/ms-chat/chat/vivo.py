"""Avisos en vivo por Channels: a qué grupos van y con qué datos.

El mensaje ya está guardado cuando se avisa. Si Redis falla, se registra y se puede leer por REST.
"""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from chat.models import MensajeChat, SalaChat
from chat.salas import participantes

logger = logging.getLogger(__name__)


def grupo_plantel(institucion_id: int) -> str:
    return f"plantel_{institucion_id}"


def grupo_cuenta(institucion_id: int, usuario_id: int) -> str:
    """Lleva el plantel: quien cambie de colegio no sigue recibiendo lo del anterior."""
    return f"cuenta_{institucion_id}_{usuario_id}"


def _destinos(sala: SalaChat) -> list[str]:
    if sala.tipo == SalaChat.Tipo.GENERAL:
        return [grupo_plantel(sala.institucion_id)]
    return [grupo_cuenta(sala.institucion_id, cuenta) for cuenta in participantes(sala)]


def aviso_mensaje(mensaje: MensajeChat) -> tuple[list[str], dict]:
    return _destinos(mensaje.sala), {
        "evento": "chat.mensaje",
        "mensaje": {
            "id": mensaje.pk,
            "sala": mensaje.sala_id,
            "autor_id": mensaje.autor_id,
            "contenido": mensaje.contenido,
            "enviado_en": mensaje.enviado_en.isoformat(),
            "leido_por": [],
        },
    }


def aviso_lectura(mensaje: MensajeChat, usuario_id: int) -> tuple[list[str], dict]:
    return _destinos(mensaje.sala), {
        "evento": "chat.leido",
        "lectura": {"mensaje_id": mensaje.pk, "sala": mensaje.sala_id, "usuario_id": usuario_id},
    }


async def emitir(destinos: list[str], datos: dict) -> None:
    try:
        capa = get_channel_layer()
        for grupo in destinos:
            await capa.group_send(grupo, {"type": "chat.evento", "datos": datos})
    except Exception:  # noqa: BLE001 - lo guardado no se pierde porque falle el aviso
        logger.warning("No se pudo enviar el aviso %s en vivo.", datos["evento"], exc_info=True)


emitir_sync = async_to_sync(emitir)
