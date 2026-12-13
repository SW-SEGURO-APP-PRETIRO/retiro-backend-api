from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    environ.Env.read_env(_env_file)

SERVICE_NAME = env("SERVICE_NAME", default="ms-estudiantes")
SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "estudiantes",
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

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["estudiantes.authentication.BearerJWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": f"Retiro Escolar Seguro · {SERVICE_NAME}",
    "DESCRIPTION": "Microservicio de padrón estudiantil, vínculos padre-estudiante y fotos cifradas.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

_jwt_public_key_inline = env("JWT_PUBLIC_KEY", default="").strip()
if _jwt_public_key_inline:
    JWT_PUBLIC_KEY = _jwt_public_key_inline
else:
    with open(env("JWT_PUBLIC_KEY_PATH"), encoding="utf-8") as _f:
        JWT_PUBLIC_KEY = _f.read()

_fernet_key_inline = env("FERNET_KEY", default="").strip()
if _fernet_key_inline:
    FERNET_KEY = _fernet_key_inline
else:
    with open(env("FERNET_KEY_PATH"), encoding="utf-8") as _f:
        FERNET_KEY = _f.read().strip()

MINIO_ENDPOINT_URL = env("MINIO_ENDPOINT_URL", default="http://minio:9000")
MINIO_ACCESS_KEY = env("MINIO_ACCESS_KEY", default="")
MINIO_SECRET_KEY = env("MINIO_SECRET_KEY", default="")
MINIO_BUCKET_DOCUMENTOS = env("MINIO_BUCKET_DOCUMENTOS", default="documentos-identidad")
MINIO_REGION = env("MINIO_REGION", default="us-east-1")

FILE_UPLOAD_MAX_MEMORY_SIZE = 5_242_880
DATA_UPLOAD_MAX_MEMORY_SIZE = 5_242_880 + 64 * 1024
FILE_UPLOAD_HANDLERS = ["estudiantes.uploads.BoundedMemoryFileUploadHandler"]

REDIS_URL = env("REDIS_URL")
RABBITMQ_URL = env("RABBITMQ_URL")

MS_INSTITUCIONES_URL = env("MS_INSTITUCIONES_URL", default="").strip().rstrip("/")
MS_INSTITUCIONES_TIMEOUT_SECONDS = env.float("MS_INSTITUCIONES_TIMEOUT_SECONDS", default=5.0)

LANGUAGE_CODE = "es"
TIME_ZONE = "America/Guayaquil"
USE_I18N = True
USE_TZ = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
