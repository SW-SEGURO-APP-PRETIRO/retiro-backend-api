from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from shared.django_settings import cargar_secreto_env, construir_configuracion_base
from shared.registro import LOGGING  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env, _base = construir_configuracion_base(
    BASE_DIR,
    service_name_default="ms-retiros",
    app_name="retiros",
    description="Sesiones de salida y pases QR.",
)
globals().update(_base)

SPECTACULAR_SETTINGS["VERSION"] = "0.1.0"  # noqa: F405
REST_FRAMEWORK.update(  # noqa: F405
    DEFAULT_PARSER_CLASSES=["rest_framework.parsers.JSONParser"],
    DEFAULT_RENDERER_CLASSES=["rest_framework.renderers.JSONRenderer"],
    EXCEPTION_HANDLER="retiros.errores.manejar_error",
)

# Clave que firma los pases. Distinta de la de autorizaciones: ningún otro servicio la recibe.
HMAC_PASES_KEY = cargar_secreto_env(
    env, inline_var="HMAC_PASES_KEY", path_var="HMAC_PASES_KEY_PATH", strip_file=True
).encode("utf-8")
if len(HMAC_PASES_KEY) < 32:
    raise ImproperlyConfigured("La clave HMAC de los pases debe tener al menos 32 bytes.")

# Sin dirección o sin token no hay a quién preguntar: no se emite nada.
MS_CUIDADORES_URL = env("MS_CUIDADORES_URL", default="").strip().rstrip("/")
MS_ESTUDIANTES_URL = env("MS_ESTUDIANTES_URL", default="").strip().rstrip("/")
MS_INSTITUCIONES_URL = env("MS_INSTITUCIONES_URL", default="").strip().rstrip("/")
MS_IDENTIDADES_URL = env("MS_IDENTIDADES_URL", default="").strip().rstrip("/")
DEPENDENCIAS_TIMEOUT_SECONDS = env.float("DEPENDENCIAS_TIMEOUT_SECONDS", default=5.0)
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
# Cada hermano consulta otros servicios, también en cada rotación. El contrato publicado usa este valor.
MAX_HERMANOS_POR_PASE = env.int("MAX_HERMANOS_POR_PASE", default=10)
if MAX_HERMANOS_POR_PASE < 1:
    raise ImproperlyConfigured("MAX_HERMANOS_POR_PASE debe ser al menos 1.")
