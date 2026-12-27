"""Configuración aislada para pruebas: llaves de un solo uso, sin servicios externos."""
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

_privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)

with tempfile.TemporaryDirectory() as _carpeta:
    _dir = Path(_carpeta)
    (_dir / "privada").write_bytes(
        _privada.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    (_dir / "publica").write_bytes(
        _privada.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    (_dir / "fernet").write_bytes(Fernet.generate_key())
    os.environ.update(
        SERVICE_NAME="ms-auth",
        DJANGO_SECRET_KEY="solo-para-pruebas",
        DB_NAME="pruebas",
        DB_USER="pruebas",
        DB_PASSWORD="pruebas",
        DB_HOST="localhost",
        JWT_PRIVATE_KEY_PATH=str(_dir / "privada"),
        JWT_PUBLIC_KEY_PATH=str(_dir / "publica"),
        FERNET_KEY_PATH=str(_dir / "fernet"),
        INTERNAL_SERVICE_TOKEN="token-interno-solo-para-pruebas-0123456789",
        REDIS_URL="redis://127.0.0.1:6399/0",
        RABBITMQ_URL="amqp://127.0.0.1:5699/",
    )
    from config.settings import *  # noqa: F403,E402

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver"]
