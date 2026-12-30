"""Traduce los errores de services.py a respuestas HTTP."""
from django.core.exceptions import ValidationError as ErrorDeDatos
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from identidades.services import ConflictoMembresia, MembresiaNoEncontrada, PerfilNoEncontrado, PermisoDenegado


class ServicioNoDisponible(Exception):
    """Falta `ms-auth`, MinIO o la llave Fernet. Responde 503 y la operación se puede repetir."""

    mensaje = "El servicio no está disponible. Intente de nuevo."


class FotoNoLegible(ServicioNoDisponible):
    """La foto del padre no se pudo leer. El mensaje no cita la clave ni el objeto."""

    mensaje = "No se pudo leer la foto del documento."


def manejar_error(exc, context):
    if isinstance(exc, ServicioNoDisponible):
        return Response({"detalle": exc.mensaje}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if isinstance(exc, PermisoDenegado):
        exc = exceptions.PermissionDenied(str(exc))
    elif isinstance(exc, (MembresiaNoEncontrada, PerfilNoEncontrado)):
        exc = exceptions.NotFound(str(exc))
    elif isinstance(exc, ConflictoMembresia):
        return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
    elif isinstance(exc, ErrorDeDatos):
        exc = exceptions.ValidationError(exc.message_dict)

    respuesta = exception_handler(exc, context)
    # DRF usa `detail`; el equipo acordó `detalle`. Los errores por campo quedan igual.
    if respuesta is not None and isinstance(respuesta.data, dict) and set(respuesta.data) == {"detail"}:
        respuesta.data = {"detalle": respuesta.data["detail"]}
    return respuesta
