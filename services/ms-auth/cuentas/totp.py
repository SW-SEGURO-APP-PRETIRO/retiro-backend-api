"""Segundo factor TOTP (RFC 6238): 6 dígitos, paso de 30 s, cada código una sola vez."""
import hmac
import time

import pyotp
from cryptography.fernet import Fernet
from django.conf import settings

from cuentas.models import Usuario

PASO_SEGUNDOS = 30
# Un paso antes y uno después: tolera un teléfono con el reloj algo desfasado.
VENTANA = 1


def nuevo_secreto(usuario: Usuario) -> str:
    """Reemplaza el secreto sin guardar la fila. Queda inactivo hasta confirmar un código."""
    secreto = pyotp.random_base32()
    usuario.totp_secreto_cifrado = _fernet().encrypt(secreto.encode()).decode()
    usuario.totp_activo = False
    usuario.totp_ultimo_paso = 0
    return secreto


def aceptar(usuario: Usuario, codigo: str) -> bool:
    """Comprueba el código y anota su paso. La fila debe estar bloqueada y luego guardarse."""
    if not usuario.totp_secreto_cifrado or not codigo:
        return False
    totp = pyotp.TOTP(_fernet().decrypt(usuario.totp_secreto_cifrado.encode()).decode(), interval=PASO_SEGUNDOS)
    actual = int(time.time()) // PASO_SEGUNDOS
    for paso in range(actual - VENTANA, actual + VENTANA + 1):
        if paso > usuario.totp_ultimo_paso and hmac.compare_digest(totp.generate_otp(paso), codigo):
            usuario.totp_ultimo_paso = paso
            return True
    return False


def _fernet() -> Fernet:
    return Fernet(settings.FERNET_KEY)
