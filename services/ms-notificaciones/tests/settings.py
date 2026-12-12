"""Configuración aislada para pruebas; no requiere SQL Server, Redis ni RabbitMQ reales."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

_clave_privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TEST_JWT_PRIVATE_KEY = _clave_privada.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("ascii")
_clave_publica = _clave_privada.public_key().public_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PublicFormat.SubjectPublicKeyInfo,
).decode("ascii")

_archivo_clave = NamedTemporaryFile(mode="w", encoding="ascii", suffix=".pem", delete=False)
_archivo_clave.write(_clave_publica)
_archivo_clave.close()
_ruta_clave = Path(_archivo_clave.name)

os.environ.setdefault("DJANGO_SECRET_KEY", "solo-para-pruebas")
os.environ.setdefault("DB_NAME", "test")
os.environ.setdefault("DB_USER", "test")
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("DB_HOST", "127.0.0.1")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6399/0")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5672/")
os.environ["JWT_PUBLIC_KEY_PATH"] = str(_ruta_clave)

try:
    from config.settings import *  # noqa: F403,E402
finally:
    _ruta_clave.unlink(missing_ok=True)

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

# Puerto local sin nada escuchando: una conexión falla al instante (rechazada), en vez
# de colgarse esperando resolver/alcanzar el host "redis" de docker-compose, que no
# existe en este entorno de pruebas. La presencia es accesoria (ver core/consumers.py).
REDIS_URL = "redis://127.0.0.1:6399/0"
