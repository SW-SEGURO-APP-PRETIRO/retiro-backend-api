"""Arranque de config.settings: TLS hacia SQL Server y origen de las llaves.

Cada caso importa la configuración en un proceso aparte, con un entorno controlado,
para no tocar la que Django ya cargó en la sesión de pytest.
"""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVICIO = Path(__file__).resolve().parents[1]
RAIZ = SERVICIO.parents[1]

# `read_env` se anula para que un `.env` local no cambie el resultado.
PROGRAMA = """
import environ
environ.Env.read_env = lambda *args, **kwargs: None
import json
from config import settings as s
print(json.dumps({
    "extra_params": s.DATABASES["default"]["OPTIONS"]["extra_params"],
    "jwt": s.JWT_PUBLIC_KEY,
    "fernet": s.FERNET_KEY,
    "hmac": repr(s.HMAC_AUTORIZACIONES_KEY),
}))
"""

HMAC_DE_ARCHIVO = "h" * 40


@pytest.fixture
def entorno(tmp_path):
    rutas = {}
    for variable, contenido in (
        ("JWT_PUBLIC_KEY_PATH", "jwt-de-archivo\n"),
        ("FERNET_KEY_PATH", "  fernet-de-archivo \r\n\n"),
        ("HMAC_AUTORIZACIONES_KEY_PATH", f" {HMAC_DE_ARCHIVO} \n\n"),
    ):
        ruta = tmp_path / variable.lower()
        ruta.write_bytes(contenido.encode())
        rutas[variable] = str(ruta)
    heredadas = {clave: os.environ[clave] for clave in ("PATH", "SYSTEMROOT") if clave in os.environ}
    return {
        **heredadas,
        **rutas,
        "PYTHONPATH": os.pathsep.join([str(SERVICIO), str(RAIZ)]),
        "DJANGO_SECRET_KEY": "solo-para-pruebas",
        "DB_NAME": "pruebas",
        "DB_USER": "pruebas",
        "DB_PASSWORD": "pruebas",
        "DB_HOST": "localhost",
        "REDIS_URL": "redis://127.0.0.1:6399/0",
        "RABBITMQ_URL": "amqp://127.0.0.1:5699/",
    }


def arrancar(entorno: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", "-c", PROGRAMA], cwd=SERVICIO, env=entorno, capture_output=True, text=True, check=False
    )


def configuracion(entorno: dict) -> dict:
    proceso = arrancar(entorno)
    assert proceso.returncode == 0, proceso.stderr
    valores = json.loads(proceso.stdout)
    valores["hmac"] = ast.literal_eval(valores["hmac"])
    return valores


@pytest.mark.parametrize(
    "variables, esperado",
    [
        ({}, "Encrypt=yes;TrustServerCertificate=no"),
        ({"DB_TRUST_SERVER_CERTIFICATE": "true"}, "Encrypt=yes;TrustServerCertificate=yes"),
        (
            {"DB_SERVER_CERTIFICATE": "/run/secrets/sqlserver_ca.pem"},
            "Encrypt=yes;TrustServerCertificate=no;ServerCertificate=/run/secrets/sqlserver_ca.pem",
        ),
        ({"DB_SERVER_CERTIFICATE": ""}, "Encrypt=yes;TrustServerCertificate=no"),
        ({"DB_ENCRYPT": "false"}, "Encrypt=no;TrustServerCertificate=no"),
    ],
)
def test_parametros_tls_de_la_base(entorno, variables, esperado):
    assert configuracion({**entorno, **variables})["extra_params"] == esperado


@pytest.mark.parametrize("en_linea", [None, "", "   "])
def test_sin_variable_en_linea_se_leen_los_archivos(entorno, en_linea):
    if en_linea is not None:
        entorno.update(JWT_PUBLIC_KEY=en_linea, FERNET_KEY=en_linea, HMAC_AUTORIZACIONES_KEY=en_linea)
    valores = configuracion(entorno)
    assert valores["jwt"] == "jwt-de-archivo\n"
    assert valores["fernet"] == "fernet-de-archivo"
    assert valores["hmac"] == HMAC_DE_ARCHIVO.encode()


def test_la_variable_en_linea_gana_al_archivo(entorno):
    entorno.update(
        JWT_PUBLIC_KEY="jwt-en-linea", FERNET_KEY=" fernet-en-linea\n", HMAC_AUTORIZACIONES_KEY=f"{'v' * 32}\n"
    )
    valores = configuracion(entorno)
    assert (valores["jwt"], valores["fernet"], valores["hmac"]) == ("jwt-en-linea", "fernet-en-linea", b"v" * 32)


def test_la_variable_en_linea_no_necesita_archivo(entorno):
    for variable in ("JWT_PUBLIC_KEY_PATH", "FERNET_KEY_PATH", "HMAC_AUTORIZACIONES_KEY_PATH"):
        del entorno[variable]
    entorno.update(JWT_PUBLIC_KEY="jwt", FERNET_KEY="fernet", HMAC_AUTORIZACIONES_KEY="v" * 32)
    assert configuracion(entorno)["hmac"] == b"v" * 32


@pytest.mark.parametrize("origen", ["variable", "archivo"])
def test_hmac_corta_impide_arrancar(entorno, origen):
    if origen == "variable":
        entorno["HMAC_AUTORIZACIONES_KEY"] = "c" * 31
    else:
        # Con los espacios supera los 32 bytes; sin ellos no.
        Path(entorno["HMAC_AUTORIZACIONES_KEY_PATH"]).write_text(f"    {'c' * 31}    \n")
    proceso = arrancar(entorno)
    assert proceso.returncode != 0
    assert "ImproperlyConfigured: La clave HMAC debe tener al menos 32 bytes." in proceso.stderr


def test_settings_no_fija_la_confianza_en_el_certificado():
    assert "TrustServerCertificate=yes" not in (SERVICIO / "config" / "settings.py").read_text(encoding="utf-8")
