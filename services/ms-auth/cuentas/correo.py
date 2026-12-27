"""Correo transaccional. Los textos no llevan nombres ni datos de menores."""
import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from django.conf import settings
from django.core.mail import send_mail
from django.db import connection

logger = logging.getLogger(__name__)
_ejecutor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="correo")


def en_segundo_plano(funcion, *args) -> None:
    """La respuesta no espera: si tardara más cuando la cuenta existe, permitiría descubrirla."""
    # Con el contexto: lleva la IP que anota `cuentas/auditoria.py`.
    _ejecutor.submit(copy_context().run, _correr, funcion, *args)


def _correr(funcion, *args) -> None:
    try:
        funcion(*args)
    except Exception as exc:  # noqa: BLE001
        anotar_fallo("No se pudo completar la recuperación", exc)
    finally:
        connection.close()


def anotar_fallo(texto: str, exc: Exception) -> None:
    """Solo el tipo del error: su texto puede citar el cuerpo, que lleva una clave o un token."""
    logger.error("%s: %s", texto, type(exc).__name__)


def enviar_clave_temporal(correo: str, clave: str) -> None:
    send_mail(
        subject="Clave temporal - Retiro Escolar Seguro",
        message=(
            "Se creó una cuenta con este correo.\n\n"
            f"Clave temporal: {clave}\n\n"
            "Vence en 72 horas. Al ingresar deberá cambiarla y activar el código de verificación.\n"
            "Nadie del colegio conoce esta clave ni se la pedirá.\n"
        ),
        from_email=None,
        recipient_list=[correo],
    )


def enviar_recuperacion(correo: str, token: str) -> None:
    # Tras `#`, el navegador no envía el token al servidor ni queda en sus registros.
    enlace = f"{settings.PASSWORD_RESET_URL}#token={token}"
    send_mail(
        subject="Recuperación de contraseña - Retiro Escolar Seguro",
        message=(
            "Alguien pidió recuperar la contraseña de esta cuenta.\n\n"
            f"Use este enlace antes de 15 minutos:\n{enlace}\n\n"
            "Si no fue usted, ignore este correo: su contraseña no cambia.\n"
        ),
        from_email=None,
        recipient_list=[correo],
    )
