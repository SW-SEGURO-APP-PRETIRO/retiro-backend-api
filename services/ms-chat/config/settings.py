from pathlib import Path

from shared.django_settings import construir_configuracion_base
from shared.registro import LOGGING  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env, _base = construir_configuracion_base(
    BASE_DIR,
    service_name_default="ms-chat",
    app_name="chat",
    description="Salas, mensajes y presencia del chat institucional.",
)
globals().update(_base)

INSTALLED_APPS.append("channels")  # noqa: F405
ASGI_APPLICATION = "config.asgi.application"
# /docs/ usa la plantilla que trae drf-spectacular.
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]

SPECTACULAR_SETTINGS["VERSION"] = "0.1.0"  # noqa: F405
REST_FRAMEWORK.update(  # noqa: F405
    DEFAULT_PERMISSION_CLASSES=["chat.permisos.ParticipaDelChat"],
    DEFAULT_PARSER_CLASSES=["rest_framework.parsers.JSONParser"],
    DEFAULT_RENDERER_CLASSES=["rest_framework.renderers.JSONRenderer"],
    EXCEPTION_HANDLER="chat.errores.manejar_error",
)

# El prefijo separa estos grupos de los de ms-notificaciones, que usa el mismo Redis.
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL], "prefix": "chat"},  # noqa: F405
    }
}

# Sin dirección o sin token no se puede comprobar el plantel del destinatario: no se abren salas privadas.
MS_IDENTIDADES_URL = env("MS_IDENTIDADES_URL", default="").strip().rstrip("/")
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
DEPENDENCIAS_TIMEOUT_SECONDS = env.float("DEPENDENCIAS_TIMEOUT_SECONDS", default=5.0)
