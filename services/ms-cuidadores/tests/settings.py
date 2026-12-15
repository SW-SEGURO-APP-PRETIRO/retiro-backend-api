"""Configuración aislada para pruebas; no requiere SQL Server, Redis, RabbitMQ ni llaves."""
import os
import secrets
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

with tempfile.TemporaryDirectory() as _carpeta:
    # Llaves de un solo uso: no se guardan en el repositorio.
    _fernet = Path(_carpeta, "fernet.key")
    _fernet.write_bytes(Fernet.generate_key())
    _hmac = Path(_carpeta, "hmac.key")
    _hmac.write_text(secrets.token_hex(32))
    # Ningún endpoint pide JWT todavía, así que el contenido no se usa.
    _jwt = Path(_carpeta, "jwt_public.pem")
    _jwt.write_text("sin uso")

    os.environ.update(
        SERVICE_NAME="ms-cuidadores",
        DJANGO_SECRET_KEY="solo-para-pruebas",
        DB_NAME="pruebas",
        DB_USER="pruebas",
        DB_PASSWORD="pruebas",
        DB_HOST="localhost",
        JWT_PUBLIC_KEY_PATH=str(_jwt),
        FERNET_KEY_PATH=str(_fernet),
        HMAC_AUTORIZACIONES_KEY_PATH=str(_hmac),
        REDIS_URL="redis://127.0.0.1:6399/0",
        RABBITMQ_URL="amqp://127.0.0.1:5699/",
    )
    from config.settings import *  # noqa: F403,E402

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver"]
