"""Configuración aislada para pruebas; no requiere SQL Server, Redis, RabbitMQ ni llaves."""
import os
import tempfile

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

# Par RSA de un solo uso: no se guarda en el repositorio.
_llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TEST_JWT_PRIVATE_KEY = _llave.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
)
with tempfile.NamedTemporaryFile(suffix=".pem", delete=False) as _archivo:
    _archivo.write(
        _llave.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )

os.environ.update(
    SERVICE_NAME="ms-identidades",
    DJANGO_SECRET_KEY="solo-para-pruebas",
    DB_NAME="pruebas",
    DB_USER="pruebas",
    DB_PASSWORD="pruebas",
    DB_HOST="localhost",
    JWT_PUBLIC_KEY_PATH=_archivo.name,
    REDIS_URL="redis://127.0.0.1:6399/0",
    RABBITMQ_URL="amqp://127.0.0.1:5699/",
    INTERNAL_SERVICE_TOKEN="token-interno-solo-para-pruebas-0123456789",
    # Llave de un solo uso. Sin MS_AUTH_URL ni MINIO_ENDPOINT_URL: las pruebas ponen dobles.
    FERNET_KEY=Fernet.generate_key().decode(),
)

from config.settings import *  # noqa: F403,E402

os.unlink(_archivo.name)

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver"]
