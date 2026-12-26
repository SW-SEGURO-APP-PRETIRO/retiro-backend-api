"""Traduce los errores de las reglas a respuestas HTTP."""
from django.core.exceptions import ValidationError as ErrorDeDatos
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from cuidadores.autorizaciones import (
    AutorizacionNoEncontrada,
    ConflictoAutorizacion,
    CuentaPendiente,
    FirmaInvalida,
)
from cuidadores.bloqueos import BloqueoDuplicado, BloqueoInactivo, BloqueoNoEncontrado
from cuidadores.puertos import ServicioNoDisponible
from cuidadores.services import ConflictoDatos, PermisoDenegado, PropuestaNoEncontrada


def manejar_error(exc, context):
    if isinstance(exc, PermisoDenegado):
        exc = exceptions.PermissionDenied(str(exc))
    elif isinstance(exc, (AutorizacionNoEncontrada, BloqueoNoEncontrado, PropuestaNoEncontrada)):
        exc = exceptions.NotFound(str(exc))
    elif isinstance(exc, (ConflictoAutorizacion, ConflictoDatos, FirmaInvalida, BloqueoDuplicado, BloqueoInactivo)):
        return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
    elif isinstance(exc, (ServicioNoDisponible, CuentaPendiente)):
        return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    elif isinstance(exc, ErrorDeDatos):
        exc = exceptions.ValidationError(exc.message_dict)

    respuesta = exception_handler(exc, context)
    # DRF usa `detail`; el equipo acordó `detalle`. Los errores por campo quedan igual.
    if respuesta is not None and isinstance(respuesta.data, dict) and set(respuesta.data) == {"detail"}:
        respuesta.data = {"detalle": respuesta.data["detail"]}
    return respuesta
