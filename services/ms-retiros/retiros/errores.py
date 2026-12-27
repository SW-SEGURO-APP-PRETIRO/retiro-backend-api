"""Traduce los errores de las reglas a respuestas HTTP."""
import logging

from redis import RedisError
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from retiros.emision import ConflictoPase, FirmaInvalida, NoEncontrado, PermisoDenegado
from retiros.puertos import ServicioNoDisponible

logger = logging.getLogger(__name__)


def manejar_error(exc, context):
    if isinstance(exc, PermisoDenegado):
        exc = exceptions.PermissionDenied(str(exc))
    elif isinstance(exc, NoEncontrado):
        exc = exceptions.NotFound(str(exc))
    elif isinstance(exc, (ConflictoPase, FirmaInvalida)):
        return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
    elif isinstance(exc, (ServicioNoDisponible, RedisError)):
        # RedisError llega de shared/jwt_auth.py: sin Redis no se sabe si el token fue revocado.
        # El detalle técnico queda en el log; al cliente le basta con saber que no se emitió.
        logger.error("Dependencia no disponible: %s", exc if isinstance(exc, ServicioNoDisponible) else "Redis")
        return Response(
            {"detalle": "No se pudo comprobar la autorización. No se emitió ningún código; intente de nuevo."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    respuesta = exception_handler(exc, context)
    # DRF usa `detail`; el equipo acordó `detalle`. Los errores por campo quedan igual.
    if respuesta is not None and isinstance(respuesta.data, dict) and set(respuesta.data) == {"detail"}:
        respuesta.data = {"detalle": respuesta.data["detail"]}
    return respuesta
