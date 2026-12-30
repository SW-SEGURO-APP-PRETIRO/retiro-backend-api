"""Traduce los errores de las reglas a respuestas HTTP."""
import logging

from redis import RedisError
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from chat.identidades import ServicioNoDisponible
from chat.salas import DatoInvalido, NoEncontrado

logger = logging.getLogger(__name__)


def manejar_error(exc, context):
    if isinstance(exc, NoEncontrado):
        exc = exceptions.NotFound(str(exc))
    elif isinstance(exc, DatoInvalido):
        return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    elif isinstance(exc, (ServicioNoDisponible, RedisError)):
        # RedisError llega de shared/jwt_auth.py: sin Redis no se sabe si el token fue revocado.
        logger.error("Dependencia no disponible: %s", exc if isinstance(exc, ServicioNoDisponible) else "Redis")
        return Response(
            {"detalle": "El servicio no está disponible. Intente de nuevo."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    respuesta = exception_handler(exc, context)
    # DRF usa `detail`; el equipo acordó `detalle`. Los errores por campo quedan igual.
    if respuesta is not None and isinstance(respuesta.data, dict) and set(respuesta.data) == {"detail"}:
        respuesta.data = {"detalle": respuesta.data["detail"]}
    return respuesta
