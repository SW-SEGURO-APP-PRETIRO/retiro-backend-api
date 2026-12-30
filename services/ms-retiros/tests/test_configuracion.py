"""Arranque de config.settings y contrato publicado."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from cryptography.fernet import Fernet
from django.core.management import call_command

SERVICIO = Path(__file__).resolve().parents[1]
RAIZ = SERVICIO.parents[1]
CONTRATO = RAIZ / "contracts" / "openapi-ms-retiros.yaml"

# `read_env` se anula para que un `.env` local no cambie el resultado.
PROGRAMA = """
import environ
environ.Env.read_env = lambda *args, **kwargs: None
from config import settings as s
print(s.HMAC_PASES_KEY.decode(), s.DATABASES["default"]["OPTIONS"]["extra_params"])
"""


def arrancar(tmp_path, clave: str) -> subprocess.CompletedProcess:
    jwt, hmac, fernet = tmp_path / "jwt.pem", tmp_path / "hmac.key", tmp_path / "fernet.key"
    jwt.write_text("jwt")
    hmac.write_text(f" {clave} \n")
    fernet.write_bytes(Fernet.generate_key())
    entorno = {
        **{k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ},
        "PYTHONPATH": os.pathsep.join([str(SERVICIO), str(RAIZ)]),
        "DJANGO_SECRET_KEY": "solo-para-pruebas",
        "DB_NAME": "pruebas", "DB_USER": "pruebas", "DB_PASSWORD": "pruebas", "DB_HOST": "localhost",
        "REDIS_URL": "redis://127.0.0.1:6399/0", "RABBITMQ_URL": "amqp://127.0.0.1:5699/",
        "JWT_PUBLIC_KEY_PATH": str(jwt), "HMAC_PASES_KEY_PATH": str(hmac), "FERNET_KEY_PATH": str(fernet),
    }
    return subprocess.run(
        [sys.executable, "-B", "-c", PROGRAMA], cwd=SERVICIO, env=entorno, capture_output=True, text=True, check=False
    )


def test_lee_la_clave_de_su_archivo_y_exige_tls(tmp_path):
    proceso = arrancar(tmp_path, "h" * 32)
    assert proceso.returncode == 0, proceso.stderr
    assert proceso.stdout.split() == ["h" * 32, "Encrypt=yes;TrustServerCertificate=no"]


def test_clave_corta_impide_arrancar(tmp_path):
    proceso = arrancar(tmp_path, "h" * 31)
    assert proceso.returncode != 0
    assert "La clave HMAC de los pases debe tener al menos 32 bytes." in proceso.stderr


def test_contrato_publicado_al_dia(tmp_path):
    generado = tmp_path / "openapi.yaml"
    call_command("spectacular", file=str(generado), validate=True, fail_on_warn=True)
    assert yaml.safe_load(generado.read_text("utf-8")) == yaml.safe_load(CONTRATO.read_text("utf-8"))


@pytest.mark.django_db
def test_health(client):
    assert client.get("/health").json() == {"estado": "ok", "servicio": "ms-retiros"}
