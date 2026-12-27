"""Llamadas a las rutas `/internos/` de otros microservicios."""
import json
import logging

import urllib3
from django.conf import settings

from cuentas.errores import Conflicto, ServicioNoDisponible

logger = logging.getLogger(__name__)

# Menor que los 5 s que espera `ms-instituciones`: así recibe el error y no un corte.
_http = urllib3.PoolManager(maxsize=10, retries=False, timeout=urllib3.Timeout(connect=1, read=2.5))


def pedir(metodo: str, url: str, cuerpo: dict | None = None) -> tuple[int, dict]:
    """Devuelve 2xx o 404. Un 409 es `Conflicto`; lo demás, `ServicioNoDisponible`."""
    cabeceras = {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN, "Content-Type": "application/json"}
    try:
        r = _http.request(metodo, url, headers=cabeceras, body=json.dumps(cuerpo) if cuerpo else None)
        datos = json.loads(r.data) if r.data and 200 <= r.status < 300 else {}
    except (urllib3.exceptions.HTTPError, ValueError) as exc:
        logger.error("Sin respuesta útil de %s %s: %s", metodo, url, type(exc).__name__)
        raise ServicioNoDisponible from exc
    if r.status == 409:
        raise Conflicto
    if r.status != 404 and not 200 <= r.status < 300:
        logger.error("%s %s respondió %s", metodo, url, r.status)
        raise ServicioNoDisponible
    return r.status, datos
