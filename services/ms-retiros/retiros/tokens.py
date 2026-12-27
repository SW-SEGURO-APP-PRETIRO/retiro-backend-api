"""El código del QR: un token al azar, sin datos dentro.

Nunca se deriva de un id, de la hora ni de una HMAC: quien viera varios podría predecir otro.
"""
import base64
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings


def nuevo_token() -> str:
    """256 bits de azar del sistema: 43 caracteres base64url."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    # Sin sal: con 256 bits de azar no hay diccionario posible, y así se busca por igualdad.
    return hashlib.sha256(token.encode()).hexdigest()


def cifrar(token: str) -> bytes:
    return _fernet().encrypt(token.encode())


def descifrar(cifrado: bytes) -> str | None:
    try:
        return _fernet().decrypt(cifrado).decode()
    except InvalidToken:
        return None


def _fernet() -> Fernet:
    # Llave propia, derivada con HKDF de la que solo tiene este servicio. La Fernet compartida
    # no sirve aquí: otros servicios la tienen y entran al mismo Redis.
    clave = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"ms-retiros/copia-qr-estatico/v1").derive(
        settings.HMAC_PASES_KEY
    )
    return Fernet(base64.urlsafe_b64encode(clave))
