from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from shared.django_settings import construir_configuracion_base
from shared.registro import LOGGING  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env, _base = construir_configuracion_base(
    BASE_DIR,
    service_name_default="ms-auth",
    app_name="cuentas",
    description="Ingreso, segundo factor, recuperación y emisión de JWT RS256.",
)
globals().update(_base)

MIDDLEWARE = [*MIDDLEWARE, "cuentas.auditoria.IpOrigen"]  # noqa: F405
REST_FRAMEWORK["EXCEPTION_HANDLER"] = "cuentas.errores.manejar_error"  # noqa: F405
REST_FRAMEWORK["DEFAULT_PARSER_CLASSES"] = ["rest_framework.parsers.JSONParser"]  # noqa: F405
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = ["rest_framework.renderers.JSONRenderer"]  # noqa: F405

# Los dos secretos se leen solo de un archivo montado, sin variable alternativa.
JWT_PRIVATE_KEY = Path(env("JWT_PRIVATE_KEY_PATH")).read_text(encoding="utf-8")
FERNET_KEY = Path(env("FERNET_KEY_PATH")).read_text(encoding="utf-8").strip()

# Abre las rutas `/internos/`. Sin un token largo el servicio no arranca.
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
if len(INTERNAL_SERVICE_TOKEN) < 32:
    raise ImproperlyConfigured("INTERNAL_SERVICE_TOKEN debe tener al menos 32 caracteres.")

MS_IDENTIDADES_URL = env("MS_IDENTIDADES_URL", default="").strip().rstrip("/")
MS_INSTITUCIONES_URL = env("MS_INSTITUCIONES_URL", default="").strip().rstrip("/")

# TLS no es configurable: estos correos llevan claves y tokens.
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 10
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Retiro Escolar Seguro <no-responder@retiro.local>")
PASSWORD_RESET_URL = env("PASSWORD_RESET_URL", default="https://localhost/recuperar")
