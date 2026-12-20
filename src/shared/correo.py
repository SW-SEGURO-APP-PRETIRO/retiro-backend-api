"""Correo transaccional de claves temporales y de recuperación.

El cuerpo lo arman solo estas funciones. No aceptan nombres de estudiantes
ni otros datos de menores. La clave viaja en el correo de la cuenta y no
en la respuesta que ve el administrador.
"""

MENSAJE_RECUPERACION = (
    "Si el correo existe, recibirás un enlace para restablecerla. "
    "Revisa también la carpeta de correo no deseado."
)
MENSAJE_ADMIN_CLAVE = "enviado"

_MARCAS_DE_MENOR = ("estudiante", "menor", "hijo", "hija", "alumno", "alumna")


class CorreoInseguro(RuntimeError):
    """SMTP sin TLS, o un cuerpo que no debe salir."""


def transporte_permitido(backend, use_tls):
    """El backend de consola vale en local. SMTP real solo con TLS."""
    nombre = (backend or "").lower()
    if "smtp" in nombre and not use_tls:
        raise CorreoInseguro("El correo transaccional exige TLS.")


def _rechazar_datos_de_menores(cuerpo):
    texto = cuerpo.lower()
    halladas = [marca for marca in _MARCAS_DE_MENOR if marca in texto]
    if halladas:
        raise CorreoInseguro("El cuerpo del correo no puede llevar datos de menores.")


def cuerpo_clave_temporal(clave, horas):
    return (
        "Retiro Escolar Seguro\n\n"
        "Tu clave temporal de acceso es:\n"
        f"{clave}\n\n"
        f"Caduca en {horas} horas. Cámbiala en el primer ingreso.\n"
        "Si no esperabas este mensaje, ignóralo y avisa a la institución.\n"
    )


def cuerpo_recuperacion(enlace, minutos):
    return (
        "Solicitaste restablecer el acceso a tu cuenta.\n"
        f"Usa este enlace antes de {minutos} minutos:\n{enlace}\n\n"
        "Si no solicitaste este cambio, ignora este correo.\n"
    )


def resultado_recuperacion(correo_existe, enviar):
    """La frase es la misma exista o no la cuenta. Solo se envía si existe."""
    if correo_existe:
        enviar()
    return MENSAJE_RECUPERACION


def enviar(destinatario, asunto, cuerpo, *, backend, use_tls, send):
    if not destinatario or "@" not in destinatario:
        raise ValueError("El correo de destino no es válido.")
    transporte_permitido(backend, use_tls)
    _rechazar_datos_de_menores(cuerpo)
    send(asunto, cuerpo, [destinatario])


def enviar_django(destinatario, asunto, cuerpo):
    from django.conf import settings
    from django.core.mail import send_mail

    def _send(subject, message, recipient_list):
        send_mail(subject, message, None, recipient_list, fail_silently=False)

    enviar(
        destinatario,
        asunto,
        cuerpo,
        backend=settings.EMAIL_BACKEND,
        use_tls=settings.EMAIL_USE_TLS,
        send=_send,
    )
