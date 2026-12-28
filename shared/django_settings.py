"""Configuración base compartida para settings.py de los microservicios Django."""
from pathlib import Path

import environ

from shared.metricas import configurar_metricas


def cargar_secreto_env(
    env: environ.Env,
    *,
    inline_var: str,
    path_var: str,
    strip_file: bool = False,
) -> str:
    """Carga un secreto desde variable inline o desde un archivo montado (ej. /run/secrets/*)."""
    valor_inline = env(inline_var, default="").strip()
    if valor_inline:
        return valor_inline
    with open(env(path_var), encoding="utf-8") as archivo:
        contenido = archivo.read()
    return contenido.strip() if strip_file else contenido


def construir_base_datos_mssql(env: environ.Env) -> dict:
    """Construye la configuración MSSQL con TLS estricto por defecto (sin TrustServerCertificate=yes fijo)."""
    db_encrypt = "yes" if env.bool("DB_ENCRYPT", default=True) else "no"
    db_trust_cert = "yes" if env.bool("DB_TRUST_SERVER_CERTIFICATE", default=False) else "no"
    db_server_cert = env("DB_SERVER_CERTIFICATE", default="").strip()

    extra_params = f"Encrypt={db_encrypt};TrustServerCertificate={db_trust_cert}"
    if db_server_cert:
        extra_params = f"{extra_params};ServerCertificate={db_server_cert}"

    return {
        "ENGINE": "mssql",
        "NAME": env("DB_NAME"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
        "HOST": env("DB_HOST"),
        "PORT": env("DB_PORT", default="1433"),
        "OPTIONS": {
            "driver": "ODBC Driver 18 for SQL Server",
            "extra_params": extra_params,
        },
    }


def construir_configuracion_base(
    base_dir: Path,
    *,
    service_name_default: str,
    app_name: str,
    description: str,
) -> tuple[environ.Env, dict]:
    """Devuelve `(env, settings_dict)` con la configuración común segura del microservicio."""
    env = environ.Env()
    env_file = base_dir / ".env"
    if env_file.exists():
        environ.Env.read_env(env_file)

    service_name = env("SERVICE_NAME", default=service_name_default)
    config = {
        "BASE_DIR": base_dir,
        "SERVICE_NAME": service_name,
        "SECRET_KEY": env("DJANGO_SECRET_KEY"),
        "DEBUG": env.bool("DJANGO_DEBUG", default=False),
        "ALLOWED_HOSTS": ["*"],
        "INSTALLED_APPS": [
            "django.contrib.contenttypes",
            "django.contrib.auth",
            "rest_framework",
            "drf_spectacular",
            app_name,
        ],
        "MIDDLEWARE": [
            "django.middleware.security.SecurityMiddleware",
            "django.middleware.common.CommonMiddleware",
        ],
        "ROOT_URLCONF": "config.urls",
        "WSGI_APPLICATION": "config.wsgi.application",
        "DATABASES": {"default": construir_base_datos_mssql(env)},
        "PASSWORD_HASHERS": [
            "django.contrib.auth.hashers.Argon2PasswordHasher",
        ],
        "REST_FRAMEWORK": {
            "DEFAULT_AUTHENTICATION_CLASSES": ["shared.drf_jwt.BearerJWTAuthentication"],
            "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
            "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
        },
        "SPECTACULAR_SETTINGS": {
            "TITLE": f"Retiro Escolar Seguro · {service_name}",
            "DESCRIPTION": description,
            "VERSION": "1.0.0",
            "SERVE_INCLUDE_SCHEMA": False,
        },
        "JWT_PUBLIC_KEY": cargar_secreto_env(
            env,
            inline_var="JWT_PUBLIC_KEY",
            path_var="JWT_PUBLIC_KEY_PATH",
        ),
        "REDIS_URL": env("REDIS_URL"),
        "RABBITMQ_URL": env("RABBITMQ_URL"),
        "LANGUAGE_CODE": "es",
        "TIME_ZONE": "America/Guayaquil",
        "USE_I18N": True,
        "USE_TZ": True,
        "DEFAULT_AUTO_FIELD": "django.db.models.BigAutoField",
    }
    configurar_metricas(config["INSTALLED_APPS"], config["MIDDLEWARE"])
    return env, config
