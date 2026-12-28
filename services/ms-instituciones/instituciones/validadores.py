"""Validadores de dominio para ms-instituciones (RUC, cédula, zona horaria, horario QR)."""
from datetime import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError

from shared.contrasenas import validar_contrasena as validar_contrasena_postulacion  # noqa: F401

HORA_APERTURA_QR_MIN = time(5, 0)
HORA_APERTURA_QR_MAX = time(10, 0)


def es_ruc_ec(valor: str) -> bool:
    """Valida la estructura del RUC ecuatoriano (13 dígitos, provincia y establecimiento)."""
    # isascii: isdigit() también acepta dígitos como "²", que int() no convierte.
    if not (isinstance(valor, str) and valor.isascii() and valor.isdigit() and len(valor) == 13):
        return False
    provincia = int(valor[:2])
    if not (1 <= provincia <= 24 or provincia == 30):
        return False
    if valor[2] not in "01234569":
        return False
    return int(valor[10:]) >= 1


def es_cedula_ec(valor: str) -> bool:
    """Valida una cédula ecuatoriana de 10 dígitos mediante algoritmo módulo 10."""
    # isascii: isdigit() también acepta dígitos como "²", que int() no convierte.
    if not (isinstance(valor, str) and valor.isascii() and valor.isdigit() and len(valor) == 10):
        return False
    provincia = int(valor[:2])
    if not (1 <= provincia <= 24 or provincia == 30):
        return False
    if int(valor[2]) >= 6:
        return False
    suma = 0
    for indice, digito in enumerate(valor[:9]):
        producto = int(digito) * (2 if indice % 2 == 0 else 1)
        suma += producto - 9 if producto > 9 else producto
    verificador = (10 - suma % 10) % 10
    return verificador == int(valor[9])


def validar_ruc_ec(valor: str) -> None:
    if not es_ruc_ec(valor):
        raise ValidationError(
            "RUC inválido: deben ser 13 dígitos, iniciar con código de provincia válido (01-24 o 30) "
            "y finalizar con un número de establecimiento distinto de 000.",
            code="ruc_invalido",
        )


def validar_cedula_ec(valor: str) -> None:
    if not es_cedula_ec(valor):
        raise ValidationError("Cédula ecuatoriana inválida.", code="cedula_invalida")


def validar_zona_horaria(valor: str) -> None:
    if not valor or not isinstance(valor, str):
        raise ValidationError("La zona horaria es obligatoria.", code="zona_horaria_invalida")
    try:
        ZoneInfo(valor.strip())
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValidationError("Zona horaria IANA inválida.", code="zona_horaria_invalida") from exc


def validar_hora_apertura_qr(valor: time) -> None:
    if not isinstance(valor, time) or valor.tzinfo is not None:
        raise ValidationError(
            "La hora de apertura del QR debe ser una hora local válida.",
            code="hora_apertura_qr_invalida",
        )
    if not (HORA_APERTURA_QR_MIN <= valor <= HORA_APERTURA_QR_MAX):
        raise ValidationError(
            "La hora de apertura del QR debe estar entre 05:00 y 10:00.",
            code="hora_apertura_qr_fuera_de_rango",
        )
