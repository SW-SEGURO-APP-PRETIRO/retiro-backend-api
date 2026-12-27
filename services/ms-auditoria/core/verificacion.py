"""Verificación de integridad de la cadena de hashes (RS-19, RS-20, RS-21).

Recalcula el hash de cada evento y lo compara contra el guardado; si no coincide,
o si el hash_anterior no coincide con el hash_propio del evento previo, la cadena
está rota (alguien alteró un registro, probablemente sin pasar por Django).
"""
import logging

from core.management.commands.consumir_auditoria import COLA_ALERTAS, _calcular_hash
from core.models import HASH_INICIAL, EventoAuditoria, UltimoEventoConocido
from shared.event_bus import publicar

logger = logging.getLogger(__name__)


def verificar_cadena(institucion_id: int) -> tuple[bool, str | None]:
    """Devuelve (True, None) si la cadena es válida, o (False, motivo) si está rota."""
    eventos = EventoAuditoria.objects.filter(institucion_id=institucion_id).order_by("secuencia")
    hash_previo_esperado = HASH_INICIAL
    ultimo_evento = None

    for evento in eventos:
        if evento.hash_anterior != hash_previo_esperado:
            return False, f"evento #{evento.secuencia}: hash_anterior no enlaza con el evento previo"

        hash_calculado = _calcular_hash(
            evento.institucion_id,
            evento.secuencia,
            evento.fecha,
            evento.actor_id,
            evento.categoria,
            evento.tipo,
            evento.resultado,
            evento.ip_origen,
            evento.detalle,
            evento.hash_anterior,
        )
        if hash_calculado != evento.hash_propio:
            return False, f"evento #{evento.secuencia}: hash_propio no coincide (fue alterado)"

        hash_previo_esperado = evento.hash_propio
        ultimo_evento = evento

    # #38: un TRUNCATE de EventoAuditoria no lo detecta ningún trigger de
    # UPDATE/DELETE, así que el bucle de arriba vería una bitácora vacía (o
    # incompleta) y la daría por válida. El checkpoint vive en otra tabla, así
    # que sobrevive al TRUNCATE y permite notar que faltan eventos.
    checkpoint = UltimoEventoConocido.objects.filter(institucion_id=institucion_id).first()
    if checkpoint:
        secuencia_vista = ultimo_evento.secuencia if ultimo_evento else 0
        hash_visto = ultimo_evento.hash_propio if ultimo_evento else HASH_INICIAL
        if secuencia_vista != checkpoint.ultima_secuencia or hash_visto != checkpoint.ultimo_hash:
            return False, (
                f"faltan eventos: el checkpoint esperaba la secuencia {checkpoint.ultima_secuencia} "
                f"pero la bitácora solo llega hasta la {secuencia_vista} "
                "(¿se borraron o truncaron eventos?)"
            )

    return True, None


def verificar_cadena_y_alertar(institucion_id: int) -> tuple[bool, str | None]:
    """Como verificar_cadena, pero si la cadena no verifica publica una alerta
    (consumida luego por ms-notificaciones) para que el equipo de seguridad
    reaccione a una posible alteración de la bitácora."""
    valida, motivo = verificar_cadena(institucion_id)
    if not valida:
        try:
            publicar(
                COLA_ALERTAS,
                {
                    "institucion_id": institucion_id,
                    "actor_id": None,
                    "motivo": f"Integridad de la bitácora comprometida: {motivo}",
                },
            )
        except Exception:  # noqa: BLE001 - la verificación ya detectó el problema; solo falla el aviso
            logger.exception("No se pudo publicar la alerta de integridad de la bitácora")
    return valida, motivo
