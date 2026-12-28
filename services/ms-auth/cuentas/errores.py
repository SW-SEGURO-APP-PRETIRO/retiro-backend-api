"""Errores con el cuerpo de contracts/auth.openapi.json: `{"error": {codigo, mensaje, detalles}}`."""
import logging

from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler


logger = logging.getLogger(__name__)


class ErrorAuth(Exception):
    codigo = "SOLICITUD_INVALIDA"
    mensaje = "La solicitud no es válida."
    http = status.HTTP_400_BAD_REQUEST

    def __init__(self, **detalles):
        """`detalles` sale en la respuesta: solo datos que quien llama puede ver."""
        super().__init__()
        self.detalles = detalles


class FiltroDemasiadoAmplio(ErrorAuth):
    mensaje = "Demasiados resultados. Agregue la institución al filtro."


class AutenticacionFallida(ErrorAuth):
    """Única respuesta de un ingreso fallido: no dice cuál fue la causa."""

    codigo = "AUTENTICACION_FALLIDA"
    mensaje = "No se pudo iniciar sesión."
    http = status.HTTP_401_UNAUTHORIZED


class TicketInvalido(ErrorAuth):
    codigo = "TICKET_INVALIDO"
    mensaje = "El ticket no es válido."


class ContrasenaActualInvalida(ErrorAuth):
    codigo = "CONTRASENA_ACTUAL_INVALIDA"
    mensaje = "La clave actual no coincide."


class PoliticaContrasena(ErrorAuth):
    codigo = "POLITICA_CONTRASENA"
    mensaje = "La clave nueva no cumple la política."


class CodigoTotpInvalido(ErrorAuth):
    codigo = "CODIGO_TOTP_INVALIDO"
    mensaje = "El código no es válido."


class TokenInvalido(ErrorAuth):
    codigo = "TOKEN_INVALIDO"
    mensaje = "El token no es válido."


class SesionInvalida(ErrorAuth):
    """El access o el refresh no sirve. No dice por qué."""

    codigo = "TOKEN_INVALIDO"
    mensaje = "La sesión no es válida."
    http = status.HTTP_401_UNAUTHORIZED


class ReautenticacionFallida(ErrorAuth):
    """No dice si falló la clave, el código o si la reautenticación está bloqueada."""

    codigo = "REAUTENTICACION_FALLIDA"
    mensaje = "No se pudo comprobar la identidad."
    http = status.HTTP_401_UNAUTHORIZED


class PermisoDenegado(ErrorAuth):
    codigo = "PERMISO_DENEGADO"
    mensaje = "No tiene permiso para esta operación."
    http = status.HTTP_403_FORBIDDEN


class ReautenticacionRequerida(ErrorAuth):
    """El access sirve, pero no trae `step_up`: hay que pasar por `reautenticar/`."""

    codigo = "REAUTENTICACION_REQUERIDA"
    mensaje = "Confirme su identidad para continuar."
    http = status.HTTP_403_FORBIDDEN


class Conflicto(ErrorAuth):
    codigo = "CONFLICTO"
    mensaje = "La operación choca con el estado actual de la cuenta."
    http = status.HTTP_409_CONFLICT


class CuentaNoEncontrada(ErrorAuth):
    codigo = "CUENTA_NO_ENCONTRADA"
    mensaje = "La cuenta no existe."
    http = status.HTTP_404_NOT_FOUND


class ServicioNoDisponible(ErrorAuth):
    """Falta otro servicio. Solo se llega aquí con las credenciales ya comprobadas."""

    codigo = "SERVICIO_NO_DISPONIBLE"
    mensaje = "El servicio no está disponible. Intente de nuevo."
    http = status.HTTP_503_SERVICE_UNAVAILABLE


def manejar_error(exc, context):
    if isinstance(exc, (exceptions.ValidationError, exceptions.ParseError, exceptions.UnsupportedMediaType)):
        exc = getattr(context.get("view"), "error_de_esquema", ErrorAuth)()
    if isinstance(exc, ErrorAuth):
        _registrar(exc, context.get("request"))
        cuerpo = {"error": {"codigo": exc.codigo, "mensaje": exc.mensaje, "detalles": exc.detalles}}
        cabeceras = {"WWW-Authenticate": "Bearer"} if isinstance(exc, SesionInvalida) else None
        return Response(cuerpo, status=exc.http, headers=cabeceras)
    return exception_handler(exc, context)


def _registrar(exc: ErrorAuth, request) -> None:
    """Ruta, código y tipo de la causa. Nunca su texto: puede citar datos de la persona."""
    grave = exc.http >= 500
    causa = type(exc.__cause__).__name__ if exc.__cause__ else "-"
    logger.log(
        logging.ERROR if grave else logging.WARNING,
        "%s %s respondió %s %s causa=%s",
        getattr(request, "method", "-"), getattr(request, "path", "-"), exc.http, exc.codigo, causa,
    )
