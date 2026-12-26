"""Validadores de datos comunes a varios servicios."""
from django.core.exceptions import ValidationError


def es_cedula_ec(valor: str) -> bool:
    """Cédula ecuatoriana: 10 dígitos, provincia válida, tercer dígito menor que 6 y verificador."""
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
    return (10 - suma % 10) % 10 == int(valor[9])


def validar_cedula_ec(valor: str) -> None:
    if not es_cedula_ec(valor):
        raise ValidationError("Cédula ecuatoriana inválida.", code="cedula_invalida")
