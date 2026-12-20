"""Validadores de dominio para ms-instituciones (RUC, cédula, zona horaria y contraseña inicial)."""
import functools
import re
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth.password_validation import CommonPasswordValidator
from django.core.exceptions import ValidationError

CONTRASENAS_COMUNES_EXTRA = frozenset(
    {
        "1234567890",
        "12345678901",
        "123456789012",
        "0123456789",
        "9876543210",
        "0000000000",
        "1111111111",
        "password12",
        "password123",
        "password1234",
        "contrasena",
        "contrasena1",
        "contrasena12",
        "contrasena123",
        "contrasena1234",
        "clave12345",
        "clave123456",
        "admin12345",
        "administrador",
        "administrador1",
        "administrador12",
        "administrador123",
        "administradora",
        "qwerty1234",
        "qwerty12345",
        "qwertyuiop",
        "colegio123",
        "colegio1234",
        "escuela123",
        "escuela1234",
        "institucion1",
        "retiroseguro",
        "retiroescolar",
        "ecuador123",
        "ecuador1234",
        "quito12345",
        "guayaquil1",
        "letmein1234",
        "welcome1234",
        "usuario123",
        "usuario1234",
        "director123",
        "rector1234",
        "seguridad1",
        "seguridad12",
        "seguridad123",
    }
)

_SECUENCIAS_TRIVIALES = (
    "01234567890123456789",
    "98765432109876543210",
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba",
    "qwertyuiopasdfghjklzxcvbnm",
    "mnbvcxzlkjhgfdsapoiuytrewq",
)


def _normalizar_texto(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto or "")
    sin_tildes = "".join(ch for ch in descompuesto if unicodedata.category(ch) != "Mn")
    return sin_tildes.casefold()


@functools.lru_cache(maxsize=1)
def _cargar_contrasenas_comunes() -> frozenset[str]:
    validador = CommonPasswordValidator()
    comunes = {_normalizar_texto(entrada) for entrada in validador.passwords if entrada}
    comunes.update(CONTRASENAS_COMUNES_EXTRA)
    return frozenset(comunes)


def _es_contrasena_comun(clave_norm: str) -> bool:
    clave_limpia = clave_norm.strip()
    if not clave_limpia:
        return True
    comunes = _cargar_contrasenas_comunes()
    if clave_limpia in comunes:
        return True
    if len(set(clave_limpia)) <= 1:
        return True
    if any(clave_limpia in secuencia for secuencia in _SECUENCIAS_TRIVIALES):
        return True

    if re.fullmatch(r"[a-z]+[0-9!@#$%^&*._-]+", clave_limpia):
        raiz = re.match(r"^[a-z]+", clave_limpia).group(0)
        if len(raiz) >= 4 and raiz in comunes:
            return True
    if re.fullmatch(r"[0-9!@#$%^&*._-]+[a-z]+", clave_limpia):
        raiz = re.search(r"[a-z]+$", clave_limpia).group(0)
        if len(raiz) >= 4 and raiz in comunes:
            return True
    return False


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


def validar_contrasena_postulacion(contrasena: str, correo: str = "", nombre_institucion: str = "") -> None:
    """Valida reglas FIA_SOS.1: 10 a 64 caracteres, sin composición obligatoria ni datos obvios."""
    if not isinstance(contrasena, str) or not (10 <= len(contrasena) <= 64):
        raise ValidationError(
            "La contraseña debe tener entre 10 y 64 caracteres.",
            code="contrasena_longitud_invalida",
        )

    clave_norm = _normalizar_texto(contrasena)
    clave_compacta = re.sub(r"[^a-z0-9]", "", clave_norm)
    if _es_contrasena_comun(clave_norm):
        raise ValidationError("La contraseña elegida es demasiado común.", code="contrasena_comun")

    correo_norm = _normalizar_texto(correo).strip()
    if correo_norm:
        if correo_norm in clave_norm:
            raise ValidationError(
                "La contraseña no puede contener el correo electrónico.",
                code="contrasena_contiene_correo",
            )
        parte_local = correo_norm.split("@", 1)[0]
        parte_local_compacta = re.sub(r"[^a-z0-9]", "", parte_local)
        tokens_correo = [t for t in re.split(r"[^a-z0-9]+", parte_local) if len(t) >= 4]
        if (
            (len(parte_local) >= 4 and parte_local in clave_norm)
            or (len(parte_local_compacta) >= 4 and parte_local_compacta in clave_compacta)
            or any(token in clave_norm for token in tokens_correo)
        ):
            raise ValidationError(
                "La contraseña no puede contener el identificador del correo electrónico.",
                code="contrasena_contiene_correo",
            )

    nombre_norm = _normalizar_texto(nombre_institucion).strip()
    if nombre_norm:
        tokens_todos = re.findall(r"[a-z0-9]+", nombre_norm)
        nombre_compacto = "".join(tokens_todos)
        tokens_relevantes = [t for t in tokens_todos if len(t) >= 4]
        if (len(nombre_compacto) >= 4 and nombre_compacto in clave_compacta) or any(
            token in clave_norm for token in tokens_relevantes
        ):
            raise ValidationError(
                "La contraseña no puede contener el nombre de la institución.",
                code="contrasena_contiene_institucion",
            )
