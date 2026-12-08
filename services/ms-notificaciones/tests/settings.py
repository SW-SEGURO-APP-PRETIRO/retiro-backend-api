"""Configuración aislada para pruebas; no requiere SQL Server, Redis ni RabbitMQ reales."""
from config.settings import *  # noqa: F403,E402

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

# Puerto local sin nada escuchando: una conexión falla al instante (rechazada), en vez
# de colgarse esperando resolver/alcanzar el host "redis" de docker-compose, que no
# existe en este entorno de pruebas. La presencia es accesoria (ver core/consumers.py).
REDIS_URL = "redis://127.0.0.1:6399/0"
