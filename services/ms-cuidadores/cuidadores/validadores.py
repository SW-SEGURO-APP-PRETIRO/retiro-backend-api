"""Validador de cédula ecuatoriana, portado del monolito (src/shared/utils/validadores.py)."""
from django.core.exceptions import ValidationError


def validar_cedula_ec(valor: str) -> None:
    if not _es_cedula(valor or ""):
        raise ValidationError("Cédula ecuatoriana inválida.", code="cedula_invalida")


def _es_cedula(valor: str) -> bool:
    # isascii: isdigit() también acepta dígitos como "²", que int() no convierte.
    if not (valor.isascii() and valor.isdigit() and len(valor) == 10):
        return False
    provincia = int(valor[:2])
    if not (1 <= provincia <= 24 or provincia == 30):
        return False
    if int(valor[2]) >= 6:
        return False
    suma = 0
    for i, c in enumerate(valor[:9]):
        n = int(c) * (2 if i % 2 == 0 else 1)
        suma += n - 9 if n > 9 else n
    return (10 - suma % 10) % 10 == int(valor[9])
