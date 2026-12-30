"""Configuración aislada para pruebas; no requiere SQL Server, Redis ni otros servicios."""
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

# Llave de un solo uso: no se guarda en el repositorio.
_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TEST_JWT_PRIVATE_KEY = _rsa.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
)

with tempfile.TemporaryDirectory() as _carpeta:
    _jwt = Path(_carpeta, "jwt_public.pem")
    _jwt.write_bytes(
        _rsa.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    os.environ.update(
        SERVICE_NAME="ms-chat",
        DJANGO_SECRET_KEY="solo-para-pruebas",
        DB_NAME="pruebas",
        DB_USER="pruebas",
        DB_PASSWORD="pruebas",
        DB_HOST="localhost",
        JWT_PUBLIC_KEY_PATH=str(_jwt),
        REDIS_URL="redis://127.0.0.1:6399/0",
        RABBITMQ_URL="amqp://127.0.0.1:5699/",
        MS_IDENTIDADES_URL="http://ms-identidades:8000",
        INTERNAL_SERVICE_TOKEN="token-interno-solo-para-pruebas-0123456789",
    )
    from config.settings import *  # noqa: F403,E402

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver"]
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
