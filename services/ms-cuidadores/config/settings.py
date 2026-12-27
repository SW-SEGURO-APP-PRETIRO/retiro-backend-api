from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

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

DATABASES = {
    "default": {
        "ENGINE": "mssql",
        "NAME": env("DB_NAME"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
        "HOST": env("DB_HOST"),
        "PORT": env("DB_PORT", default="1433"),
        "OPTIONS": {
            "driver": "ODBC Driver 18 for SQL Server",
            "extra_params": "TrustServerCertificate=yes",
        },
    }
}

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

with open(env("JWT_PUBLIC_KEY_PATH")) as _f:
    JWT_PUBLIC_KEY = _f.read()

# Llave que cifra las fotos de documento. Vive fuera de la base y del repositorio.
with open(env("FERNET_KEY_PATH")) as _f:
    FERNET_KEY = _f.read().strip()

# Clave que firma las autorizaciones (RS-25). Vive fuera de la base y del repositorio.
with open(env("HMAC_AUTORIZACIONES_KEY_PATH"), "rb") as _f:
    HMAC_AUTORIZACIONES_KEY = _f.read().strip()
if len(HMAC_AUTORIZACIONES_KEY) < 32:
    raise ImproperlyConfigured("La clave HMAC debe tener al menos 32 bytes.")

# Consulta de vínculos padre-estudiante. Vacío: no se concede ninguno.
MS_ESTUDIANTES_URL = env("MS_ESTUDIANTES_URL", default="").strip().rstrip("/")
MS_ESTUDIANTES_TIMEOUT_SECONDS = env.float("MS_ESTUDIANTES_TIMEOUT_SECONDS", default=5.0)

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
