"""Marca en Redis: una cuenta ya no puede usar pases emitidos hasta cierto instante.

La escriben `ms-auth` al bloquear, `ms-identidades` al dar de baja y el worker de
`ms-retiros` al atender el aviso. La leen la emisión y la puerta de `ms-retiros`.
Así el QR deja de servir aunque la fila todavía no se haya anulado.
"""
import logging
from datetime import datetime

import redis
from django.conf import settings

from shared.jwt_plazos import VIDA_ACCESS_SEGUNDOS

logger = logging.getLogger(__name__)

# Pasada la vida de un access, el que existía al revocar ya venció. El doble cubre la petición en curso.
VIDA_MARCA = 2 * VIDA_ACCESS_SEGUNDOS

# La usan los servicios que no tienen otro cliente. `ms-auth` pasa el suyo.
cliente = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=3, socket_connect_timeout=3)


def clave_cuenta(usuario_id: int, institucion_id: int | None) -> str:
    return f"retiros:cuenta_revocada:{usuario_id}:{institucion_id or 'todos'}"


def anotar_cuenta(conexion, usuario_id: int, institucion_id: int | None, hasta: datetime) -> None:
    """Los access emitidos hasta ese momento ya no sirven. Sin plantel, en ninguno.

    Un aviso atrasado no acorta una revocación más nueva.
    """
    clave = clave_cuenta(usuario_id, institucion_id)
    anterior = _leer(conexion, clave)
    if anterior is None or anterior < hasta:
        conexion.set(clave, hasta.isoformat(), ex=VIDA_MARCA)


def cuenta_revocada(conexion, usuario_id: int, institucion_id: int, acceso_emitido_en: datetime) -> bool:
    """Verdadero si ese access es anterior a un bloqueo global o a la baja en ese plantel."""
    marcas = (_leer(conexion, clave_cuenta(usuario_id, plantel)) for plantel in (None, institucion_id))
    return any(hasta is not None and acceso_emitido_en <= hasta for hasta in marcas)


def anotar_sin_tumbar(usuario_id: int, institucion_id: int | None, hasta: datetime) -> None:
    """La baja ya quedó guardada: si Redis no responde, el aviso encolado lo reintenta."""
    try:
        anotar_cuenta(cliente, usuario_id, institucion_id, hasta)
    except redis.RedisError:
        logger.error(
            "Sin marca de pases: usuario_id=%s institucion_id=%s", usuario_id, institucion_id, exc_info=True
        )


def _leer(conexion, clave: str) -> datetime | None:
    valor = conexion.get(clave)
    if not valor:
        return None
    if isinstance(valor, bytes):
        valor = valor.decode()
    return datetime.fromisoformat(valor)
