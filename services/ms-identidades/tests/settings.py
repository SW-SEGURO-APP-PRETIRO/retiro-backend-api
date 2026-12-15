"""Configuración aislada para pruebas; no requiere SQL Server, Redis, RabbitMQ ni llaves."""
import os
import tempfile

# config/settings.py lee la llave pública desde un archivo: aquí basta uno vacío.
_llave = tempfile.NamedTemporaryFile(suffix=".pem", delete=False)
_llave.close()

os.environ.update(
    DJANGO_SECRET_KEY="solo-para-pruebas",
    DB_NAME="pruebas",
    DB_USER="pruebas",
    DB_PASSWORD="pruebas",
    DB_HOST="localhost",
    JWT_PUBLIC_KEY_PATH=_llave.name,
    REDIS_URL="redis://127.0.0.1:6399/0",
    RABBITMQ_URL="amqp://127.0.0.1:5699/",
)

from config.settings import *  # noqa: F403,E402

os.unlink(_llave.name)

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver"]
