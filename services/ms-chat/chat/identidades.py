"""Consulta a `ms-identidades`: si una cuenta usa el chat de un plantel.

Falla cerrada: sin una respuesta clara no se abre la sala. El cortacircuito solo cuenta fallos de
red y HTTP 500 o más.
"""
import json

import pybreaker
import urllib3
from django.conf import settings

from chat.permisos import ROLES_CHAT


class ServicioNoDisponible(Exception):
    """ms-identidades no responde, responde algo inesperado o no está configurado."""


cortacircuito = pybreaker.CircuitBreaker(fail_max=5, reset_timeout=30, name="ms-identidades")
_pool = urllib3.PoolManager(retries=False)


def _pedir(url: str):
    plazo = settings.DEPENDENCIAS_TIMEOUT_SECONDS
    try:
        respuesta = _pool.request(
            "GET",
            url,
            headers={"Accept": "application/json", "X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
            timeout=urllib3.Timeout(connect=plazo, read=plazo),
            redirect=False,
        )
    except (urllib3.exceptions.HTTPError, OSError) as exc:
        raise ServicioNoDisponible("ms-identidades no responde.") from exc
    if respuesta.status >= 500:
        raise ServicioNoDisponible(f"ms-identidades respondió HTTP {respuesta.status}.")
    return respuesta


def usa_el_chat_en(usuario_id: int, institucion_id: int) -> bool:
    """True si la cuenta tiene en ese plantel una membresía activa con un rol del chat."""
    if not settings.MS_IDENTIDADES_URL or not settings.INTERNAL_SERVICE_TOKEN:
        raise ServicioNoDisponible("Falta MS_IDENTIDADES_URL o INTERNAL_SERVICE_TOKEN.")
    url = f"{settings.MS_IDENTIDADES_URL}/api/v1/identidades/internos/usuarios/{usuario_id}/contexto/"
    try:
        respuesta = cortacircuito.call(_pedir, url)
    except pybreaker.CircuitBreakerError as exc:
        raise ServicioNoDisponible("ms-identidades no responde.") from exc
    if respuesta.status == 404:
        return False
    if respuesta.status != 200:
        raise ServicioNoDisponible(f"ms-identidades respondió HTTP {respuesta.status}.")
    try:
        membresias = json.loads(respuesta.data.decode("utf-8"))["membresias"]
        return any(m["institucion_id"] == institucion_id and m["rol"] in ROLES_CHAT for m in membresias)
    except (KeyError, TypeError, ValueError) as exc:
        raise ServicioNoDisponible("ms-identidades devolvió una respuesta inesperada.") from exc
