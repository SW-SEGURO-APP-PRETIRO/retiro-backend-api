"""Las mismas pruebas contra SQL Server y Redis reales, para la concurrencia. Ver el README.

Use contenedores propios y desechables: Django crea y borra ahí la base `test_retiros`.
"""
import os

from tests.settings import *  # noqa: F403

DATABASES = {
    "default": {
        "ENGINE": "mssql",
        "NAME": "retiros",
        "HOST": os.environ["PRUEBAS_SQLSERVER_HOST"],
        "PORT": os.environ.get("PRUEBAS_SQLSERVER_PORT", "1433"),
        "USER": "sa",
        "PASSWORD": os.environ["PRUEBAS_SQLSERVER_PASSWORD"],
        "OPTIONS": {
            "driver": "ODBC Driver 18 for SQL Server",
            "extra_params": "Encrypt=yes;TrustServerCertificate=yes",
        },
    }
}
PRUEBAS_REDIS_URL = os.environ["PRUEBAS_REDIS_URL"]
# Solo la usa la prueba del consumidor de punta a punta; sin ella se omite.
PRUEBAS_RABBITMQ_URL = os.environ.get("PRUEBAS_RABBITMQ_URL", "")
