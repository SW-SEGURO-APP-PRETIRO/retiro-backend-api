"""Crea un administrador del sistema. Hay que ejecutarlo dentro del servidor de `ms-auth`."""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from cuentas.altas import crear_admin_sistema
from cuentas.errores import ErrorAuth
from shared.validadores import validar_cedula_ec


class Command(BaseCommand):
    help = "Crea un ADMIN_SISTEMA y le envía por correo una clave temporal de 72 horas."

    def add_arguments(self, parser):
        parser.add_argument("--correo", required=True)
        parser.add_argument("--cedula", required=True)
        parser.add_argument("--nombres", required=True)
        parser.add_argument("--apellidos", required=True)
        parser.add_argument("--telefono", default="")

    def handle(self, *args, correo, cedula, nombres, apellidos, telefono, **opciones):
        try:
            validate_email(correo)
            validar_cedula_ec(cedula)
        except ValidationError as exc:
            raise CommandError(exc.messages[0]) from exc
        persona = {"cedula": cedula, "nombres": nombres, "apellidos": apellidos, "telefono": telefono}
        try:
            crear_admin_sistema(correo, persona)
        except ErrorAuth as exc:
            raise CommandError(f"{exc.codigo}: {exc.mensaje}") from exc
        # La clave no se imprime: solo la recibe la persona en su correo.
        self.stdout.write("Listo. La clave temporal se envió al correo indicado.")
