"""Validadores de dominio para ms-instituciones (RUC, cédula, zona horaria y contraseña inicial)."""
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError

CONTRASENAS_COMUNES = frozenset(
    {
        "1234567890",
        "0123456789",
        "0000000000",
        "1111111111",
        "password123",
        "password1234",
        "contrasena123",
        "admin12345",
        "qwerty1234",
        "qwertyuiop",
        "retiroseguro",
        "retiroescolar",
        "letmein1234",
        "welcome1234",
    }
)


def es_ruc_ec(valor: str) -> bool:
    """Valida la estructura del RUC ecuatoriano (13 dígitos, provincia y establecimiento)."""
    if not valor or not (valor.isdigit() and len(valor) == 13):
        return False
    provincia = int(valor[:2])
    if not (1 <= provincia <= 24 or provincia == 30):
        return False
    if valor[2] not in "01234569":
        return False
    return int(valor[10:]) >= 1


def es_cedula_ec(valor: str) -> bool:
    """Valida una cédula ecuatoriana de 10 dígitos mediante algoritmo módulo 10."""
    if not valor or not (valor.isdigit() and len(valor) == 10):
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
    if not es_ruc_ec(valor or ""):
        raise ValidationError(
            "RUC inválido: deben ser 13 dígitos, iniciar con código de provincia válido (01-24 o 30) "
            "y finalizar con un número de establecimiento distinto de 000.",
            code="ruc_invalido",
        )


def validar_cedula_ec(valor: str) -> None:
    if not es_cedula_ec(valor or ""):
        raise ValidationError("Cédula ecuatoriana inválida.", code="cedula_invalida")


def validar_zona_horaria(valor: str) -> None:
    if not valor or not isinstance(valor, str):
        raise ValidationError("La zona horaria es obligatoria.", code="zona_horaria_invalida")
    try:
        ZoneInfo(valor.strip())
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValidationError("Zona horaria IANA inválida.", code="zona_horaria_invalida") from exc


def validar_contrasena_postulacion(contrasena: str, correo: str = "", nombre_institucion: str = "") -> None:
    """Valida reglas FIA_SOS.1: 10 a 64 caracteres, sin composición obligatoria ni datos obvios."""
    if not isinstance(contrasena, str) or not (10 <= len(contrasena) <= 64):
        raise ValidationError(
            "La contraseña debe tener entre 10 y 64 caracteres.",
            code="contrasena_longitud_invalida",
        )

    clave_lower = contrasena.lower()
    if clave_lower in CONTRASENAS_COMUNES:
        raise ValidationError("La contraseña elegida es demasiado común.", code="contrasena_comun")

    correo_limpio = (correo or "").strip().lower()
    if correo_limpio:
        if correo_limpio in clave_lower:
            raise ValidationError(
                "La contraseña no puede contener el correo electrónico.",
                code="contrasena_contiene_correo",
            )
        parte_local = correo_limpio.split("@", 1)[0]
        if len(parte_local) >= 4 and parte_local in clave_lower:
            raise ValidationError(
                "La contraseña no puede contener el identificador del correo electrónico.",
                code="contrasena_contiene_correo",
            )

    nombre_limpio = (nombre_institucion or "").strip().lower()
    if len(nombre_limpio) >= 4:
        palabras = [p for p in nombre_limpio.replace("-", " ").split() if len(p) >= 4]
        if nombre_limpio.replace(" ", "") in clave_lower.replace(" ", "") or any(
            palabra in clave_lower for palabra in palabras
        ):
            raise ValidationError(
                "La contraseña no puede contener el nombre de la institución.",
                code="contrasena_contiene_institucion",
            )
