"""Arranque de config.settings: TLS hacia SQL Server y origen de las llaves.

Cada caso importa la configuración en un proceso aparte, con un entorno controlado,
para no tocar la que Django ya cargó en la sesión de pytest.
"""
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
}))
"""


@pytest.fixture
def entorno(tmp_path):
    llave = tmp_path / "jwt_public.pem"
    llave.write_bytes(b"jwt-de-archivo\n")
    heredadas = {clave: os.environ[clave] for clave in ("PATH", "SYSTEMROOT") if clave in os.environ}
    return {
        **heredadas,
        "PYTHONPATH": os.pathsep.join([str(SERVICIO), str(RAIZ)]),
        "DJANGO_SECRET_KEY": "solo-para-pruebas",
        "DB_NAME": "pruebas",
        "DB_USER": "pruebas",
        "DB_PASSWORD": "pruebas",
        "DB_HOST": "localhost",
        "JWT_PUBLIC_KEY_PATH": str(llave),
        "REDIS_URL": "redis://127.0.0.1:6399/0",
        "RABBITMQ_URL": "amqp://127.0.0.1:5699/",
    }


def configuracion(entorno: dict) -> dict:
    proceso = subprocess.run(
        [sys.executable, "-B", "-c", PROGRAMA], cwd=SERVICIO, env=entorno, capture_output=True, text=True, check=False
    )
    assert proceso.returncode == 0, proceso.stderr
    return json.loads(proceso.stdout)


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
def test_sin_variable_en_linea_se_lee_el_archivo(entorno, en_linea):
    if en_linea is not None:
        entorno["JWT_PUBLIC_KEY"] = en_linea
    assert configuracion(entorno)["jwt"] == "jwt-de-archivo\n"


def test_la_variable_en_linea_gana_al_archivo(entorno):
    assert configuracion({**entorno, "JWT_PUBLIC_KEY": "jwt-en-linea"})["jwt"] == "jwt-en-linea"


def test_la_variable_en_linea_no_necesita_archivo(entorno):
    del entorno["JWT_PUBLIC_KEY_PATH"]
    assert configuracion({**entorno, "JWT_PUBLIC_KEY": "jwt-en-linea"})["jwt"] == "jwt-en-linea"


@pytest.mark.parametrize("variables", [{}, {"FERNET_KEY": "", "FERNET_KEY_PATH": ""}, {"FERNET_KEY": "  "}])
def test_sin_fernet_arranca_con_la_llave_vacia(entorno, variables):
    assert configuracion({**entorno, **variables})["fernet"] == ""


@pytest.mark.parametrize("en_linea", [None, ""])
def test_fernet_se_lee_del_archivo_sin_el_salto_final(entorno, tmp_path, en_linea):
    ruta = tmp_path / "fernet.key"
    ruta.write_bytes(b"fernet-de-archivo\r\n")
    entorno["FERNET_KEY_PATH"] = str(ruta)
    if en_linea is not None:
        entorno["FERNET_KEY"] = en_linea
    assert configuracion(entorno)["fernet"] == "fernet-de-archivo"


def test_la_fernet_en_linea_gana_al_archivo(entorno, tmp_path):
    entorno.update(FERNET_KEY="fernet-en-linea", FERNET_KEY_PATH=str(tmp_path / "no-existe"))
    assert configuracion(entorno)["fernet"] == "fernet-en-linea"


def test_settings_no_fija_la_confianza_en_el_certificado():
    assert "TrustServerCertificate=yes" not in (SERVICIO / "config" / "settings.py").read_text(encoding="utf-8")
