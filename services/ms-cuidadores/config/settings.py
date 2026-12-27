from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

from shared.django_settings import cargar_secreto_env, construir_base_datos_mssql
from shared.registro import LOGGING  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SERVICE_NAME = env("SERVICE_NAME", default="ms-cuidadores")
SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "cuidadores",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# TLS estricto por defecto: Encrypt=yes y TrustServerCertificate=no (DB_ENCRYPT,
# DB_TRUST_SERVER_CERTIFICATE y DB_SERVER_CERTIFICATE). El Compose local confía en el certificado autofirmado.
DATABASES = {"default": construir_base_datos_mssql(env)}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["cuidadores.authentication.BearerJWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "EXCEPTION_HANDLER": "cuidadores.errores.manejar_error",
}

SPECTACULAR_SETTINGS = {
    "TITLE": f"Retiro Escolar Seguro · {SERVICE_NAME}",
    "DESCRIPTION": "Cuidadores fijos y temporales, autorizaciones y personas bloqueadas.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # Dos campos se llaman `estado`: sin nombre propio, el contrato recibe uno generado.
    "ENUM_NAME_OVERRIDES": {
        "EstadoEnum": "cuidadores.models.AutorizacionCuidador.Estado",
        "EstadoPropuestaEnum": "cuidadores.models.PropuestaFijo.Estado",
    },
}

# Cada secreto llega en una variable o, si está vacía, en el archivo de su ruta (/run/secrets/... en Compose).
JWT_PUBLIC_KEY = cargar_secreto_env(env, inline_var="JWT_PUBLIC_KEY", path_var="JWT_PUBLIC_KEY_PATH")

# Llave que cifra las fotos de documento. Vive fuera de la base y del repositorio.
FERNET_KEY = cargar_secreto_env(env, inline_var="FERNET_KEY", path_var="FERNET_KEY_PATH", strip_file=True)

# Clave que firma las autorizaciones (RS-25). Vive fuera de la base y del repositorio.
# Es texto (el script de secretos la genera en hexadecimal): un archivo binario no se puede leer.
HMAC_AUTORIZACIONES_KEY = cargar_secreto_env(
    env, inline_var="HMAC_AUTORIZACIONES_KEY", path_var="HMAC_AUTORIZACIONES_KEY_PATH", strip_file=True
).encode("utf-8")
if len(HMAC_AUTORIZACIONES_KEY) < 32:
    raise ImproperlyConfigured("La clave HMAC debe tener al menos 32 bytes.")

# Consulta de vínculos padre-estudiante. Vacío: no se concede ninguno.
MS_ESTUDIANTES_URL = env("MS_ESTUDIANTES_URL", default="").strip().rstrip("/")
MS_ESTUDIANTES_TIMEOUT_SECONDS = env.float("MS_ESTUDIANTES_TIMEOUT_SECONDS", default=5.0)

# Cuenta del fijo al aprobarlo. Vacío: la aprobación queda hecha y la cuenta, pendiente.
# Mayor que el de ms-estudiantes: ms-identidades espera a ms-auth, que envía el correo.
MS_IDENTIDADES_URL = env("MS_IDENTIDADES_URL", default="").strip().rstrip("/")
MS_IDENTIDADES_TIMEOUT_SECONDS = env.float("MS_IDENTIDADES_TIMEOUT_SECONDS", default=30.0)

# Fotos cifradas del documento del cuidador. Sin MINIO_ENDPOINT_URL, registrar responde 503.
MINIO_ENDPOINT_URL = env("MINIO_ENDPOINT_URL", default="").strip()
MINIO_ACCESS_KEY = env("MINIO_ACCESS_KEY", default="")
MINIO_SECRET_KEY = env("MINIO_SECRET_KEY", default="")
MINIO_BUCKET_DOCUMENTOS = env("MINIO_BUCKET_DOCUMENTOS", default="documentos-identidad")
MINIO_REGION = env("MINIO_REGION", default="us-east-1")

# Token que presentan otros servicios en las rutas `/internos/`. Vacío: nadie entra.
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
if INTERNAL_SERVICE_TOKEN and len(INTERNAL_SERVICE_TOKEN) < 32:
    raise ImproperlyConfigured("INTERNAL_SERVICE_TOKEN debe tener al menos 32 caracteres.")

REDIS_URL = env("REDIS_URL")
RABBITMQ_URL = env("RABBITMQ_URL")

LANGUAGE_CODE = "es"
TIME_ZONE = "America/Guayaquil"
USE_TZ = True

from shared.metricas import configurar_metricas

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
configurar_metricas(INSTALLED_APPS, MIDDLEWARE)
