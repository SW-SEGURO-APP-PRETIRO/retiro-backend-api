"""Verificación de integridad de la cadena de hashes (RS-19, RS-20, RS-21).

Recalcula el hash de cada evento y lo compara contra el guardado; si no coincide,
o si el hash_anterior no coincide con el hash_propio del evento previo, la cadena
está rota (alguien alteró un registro, probablemente sin pasar por Django).
"""
from core.management.commands.consumir_auditoria import _calcular_hash
from core.models import HASH_INICIAL, EventoAuditoria


def verificar_cadena(institucion_id: int) -> tuple[bool, str | None]:
    """Devuelve (True, None) si la cadena es válida, o (False, motivo) si está rota."""
    eventos = EventoAuditoria.objects.filter(institucion_id=institucion_id).order_by("secuencia")
    hash_previo_esperado = HASH_INICIAL

    for evento in eventos:
        if evento.hash_anterior != hash_previo_esperado:
            return False, f"evento #{evento.secuencia}: hash_anterior no enlaza con el evento previo"

        hash_calculado = _calcular_hash(
            evento.institucion_id,
            evento.secuencia,
            evento.fecha,
            evento.actor_id,
            evento.tipo,
            evento.detalle,
            evento.hash_anterior,
        )
        if hash_calculado != evento.hash_propio:
            return False, f"evento #{evento.secuencia}: hash_propio no coincide (fue alterado)"

        hash_previo_esperado = evento.hash_propio

    return True, None
