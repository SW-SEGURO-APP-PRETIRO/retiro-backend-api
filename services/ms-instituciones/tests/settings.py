"""Configuración aislada para pruebas y generación de esquema/migraciones sin SQL Server real."""
import os

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_private_pem = _private_key.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("utf-8")
_public_pem = _private_key.public_key().public_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PublicFormat.SubjectPublicKeyInfo,
).decode("utf-8")

os.environ.setdefault("SERVICE_NAME", "ms-instituciones")
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-key-ms-instituciones")
os.environ.setdefault("DJANGO_DEBUG", "false")
os.environ.setdefault("DB_NAME", "db_instituciones")
os.environ.setdefault("DB_USER", "usr_instituciones")
os.environ.setdefault("DB_PASSWORD", "test-only-password")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("JWT_PUBLIC_KEY", _public_pem)
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6399/0")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5672/")

from config.settings import *  # noqa: F403,E402

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
TEST_JWT_PRIVATE_KEY = _private_pem
JWT_PUBLIC_KEY = _public_pem
