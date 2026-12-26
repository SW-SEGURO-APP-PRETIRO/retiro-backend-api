"""Validadores de dominio para ms-estudiantes (cédula ecuatoriana y fecha de nacimiento)."""
from datetime import date

from django.core.exceptions import ValidationError


def es_cedula_ec(valor: str) -> bool:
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


def validar_cedula_ec(valor: str) -> None:
    if not es_cedula_ec(valor):
        raise ValidationError("Cédula ecuatoriana inválida.", code="cedula_invalida")


def validar_fecha_nacimiento(valor: date) -> None:
    if valor is None:
        raise ValidationError("La fecha de nacimiento es obligatoria.", code="fecha_obligatoria")
    if valor > date.today():
        raise ValidationError(
            "La fecha de nacimiento no puede ser futura.",
            code="fecha_nacimiento_futura",
        )
