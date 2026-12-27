"""Política de contraseñas FIA_SOS.1, común a los servicios que reciben una clave nueva."""
import functools
import re
import unicodedata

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


def validar_contrasena(contrasena: str, correo: str = "", nombre_institucion: str = "") -> None:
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
