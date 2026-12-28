from pathlib import Path

import environ

from shared.django_settings import cargar_secreto_env, construir_base_datos_mssql
from shared.registro import LOGGING  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SERVICE_NAME = env("SERVICE_NAME", default="ms-identidades")
SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "identidades",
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
    "DEFAULT_AUTHENTICATION_CLASSES": ["identidades.authentication.BearerJWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "EXCEPTION_HANDLER": "identidades.errores.manejar_error",
}

SPECTACULAR_SETTINGS = {
    "TITLE": f"Retiro Escolar Seguro · {SERVICE_NAME}",
    "DESCRIPTION": "Perfiles civiles y membresías por plantel.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # Dos campos se llaman `rol` con listas distintas: cada una lleva su nombre en el contrato.
    "ENUM_NAME_OVERRIDES": {
        "RolEnum": "identidades.models.MembresiaInstitucion.Rol",
        "RolAdministradorEnum": "identidades.serializers.CrearPerfilSerializer.ROLES",
    },
}

# Llega en JWT_PUBLIC_KEY o, si está vacía, en el archivo de JWT_PUBLIC_KEY_PATH (/run/secrets/... en Compose).
JWT_PUBLIC_KEY = cargar_secreto_env(env, inline_var="JWT_PUBLIC_KEY", path_var="JWT_PUBLIC_KEY_PATH")

REDIS_URL = env("REDIS_URL")
RABBITMQ_URL = env("RABBITMQ_URL")

# Abre las rutas `/internos/`. Vacío, no entra nadie.
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()

# Alta de padre y guardia (BE-1.8). Sin estas variables el alta responde 503 y no guarda nada; el
# resto del servicio, y el worker de avisos, arrancan igual.
MS_AUTH_URL = env("MS_AUTH_URL", default="").strip()
# Activar la cuenta envía el correo con la clave dentro de la misma petición a ms-auth.
MS_AUTH_TIMEOUT_SECONDS = env.float("MS_AUTH_TIMEOUT_SECONDS", default=10.0)
# Cifra la foto del documento del padre. Variable o archivo (/run/secrets/fernet_key en Compose).
FERNET_KEY = (
    cargar_secreto_env(env, inline_var="FERNET_KEY", path_var="FERNET_KEY_PATH", strip_file=True)
    if env("FERNET_KEY", default="").strip() or env("FERNET_KEY_PATH", default="").strip()
    else ""
)
MINIO_ENDPOINT_URL = env("MINIO_ENDPOINT_URL", default="").strip()
MINIO_ACCESS_KEY = env("MINIO_ACCESS_KEY", default="")
MINIO_SECRET_KEY = env("MINIO_SECRET_KEY", default="")
MINIO_BUCKET_DOCUMENTOS = env("MINIO_BUCKET_DOCUMENTOS", default="documentos-identidad")
MINIO_REGION = env("MINIO_REGION", default="us-east-1")

PAGINACION_TAMANO = env.int("PAGINACION_TAMANO", default=20)
PAGINACION_MAXIMO = env.int("PAGINACION_MAXIMO", default=100)

LANGUAGE_CODE = "es"
TIME_ZONE = "America/Guayaquil"
USE_TZ = True

from shared.metricas import configurar_metricas

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
configurar_metricas(INSTALLED_APPS, MIDDLEWARE)
