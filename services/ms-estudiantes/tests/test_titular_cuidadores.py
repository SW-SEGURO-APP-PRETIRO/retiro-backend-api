"""Pruebas de integración de vínculos padre-estudiante con ms-cuidadores (pase titular, #28)."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import urllib3
from rest_framework.test import APIClient

from estudiantes.cuidadores_client import (
    CuidadoresNoDisponibleClient,
    CuidadoresServicioError,
    HttpCuidadoresClient,
    TitularConflictoError,
    get_cuidadores_client,
    set_cuidadores_client,
)
from estudiantes.models import Estudiante, RelacionPadreEstudiante
from tests.conftest import emitir_jwt

SERVICIO_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICIO_DIR.parents[1]
URL_RELACIONES = "/api/v1/estudiantes/relaciones-padre-estudiante/"


class _FakeResponse:
    def __init__(self, status: int, body: bytes | str = b"{}") -> None:
        self.status = status
        self.data = body.encode("utf-8") if isinstance(body, str) else body


class _FakeHttp:
    def __init__(self, response=None, exc=None) -> None:
        self.response = response
        self.exc = exc
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        if self.exc is not None:
            raise self.exc
        return self.response


def _cliente_admin(institucion_id: int = 1, step_up: bool = True) -> APIClient:
    token, _ = emitir_jwt(rol="ADMIN_ESCOLAR", institucion_id=institucion_id, step_up=step_up)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def _crear_estudiante(institucion_id: int = 1, cedula: str = "1710034065") -> Estudiante:
    return Estudiante.objects.create(
        institucion_id=institucion_id,
        cedula=cedula,
        nombres="Mateo",
        apellidos="Ramos",
        fecha_nacimiento=date(2016, 5, 10),
        curso_id=1,
        estado=Estudiante.Estado.ACTIVO,
    )


@pytest.mark.django_db
def test_vincular_padre_llama_a_ms_cuidadores_titulares_al_crear_y_al_reactivar(
    fake_cuidadores_client,
    eventos_publicados,
):
    estudiante = _crear_estudiante()
    client = _cliente_admin()

    resp = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp.status_code == 201
    assert fake_cuidadores_client.llamadas == [
        {"institucion_id": 1, "estudiante_id": estudiante.pk, "perfil_id": 501}
    ]
    assert RelacionPadreEstudiante.objects.filter(
        institucion_id=1, estudiante=estudiante, padre_perfil_id=501, vigente=True
    ).exists()

    # Si ya está vigente, responde 409 sin llamar otra vez a ms-cuidadores.
    resp_dup = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp_dup.status_code == 409
    assert len(fake_cuidadores_client.llamadas) == 1

    # Revocar y volver a vincular reactiva el vínculo y vuelve a llamar a internos/titulares/.
    relacion_id = resp.data["id"]
    resp_rev = client.post(f"{URL_RELACIONES}{relacion_id}/revocar/")
    assert resp_rev.status_code == 200
    assert RelacionPadreEstudiante.objects.get(pk=relacion_id).vigente is False

    resp_react = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp_react.status_code == 201
    assert len(fake_cuidadores_client.llamadas) == 2
    assert fake_cuidadores_client.llamadas[-1] == {
        "institucion_id": 1,
        "estudiante_id": estudiante.pk,
        "perfil_id": 501,
    }
    assert RelacionPadreEstudiante.objects.get(pk=relacion_id).vigente is True
    assert sum(1 for _, ev in eventos_publicados if ev["tipo"] == "relacion_padre_estudiante.creada") == 2


@pytest.mark.django_db
def test_vincular_padre_hace_rollback_con_409_si_ms_cuidadores_rechaza_titular(
    fake_cuidadores_client,
    eventos_publicados,
):
    estudiante = _crear_estudiante()
    fake_cuidadores_client.bloqueados.add((1, estudiante.pk, 501))
    client = _cliente_admin()

    resp = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp.status_code == 409
    assert "bloqueado" in resp.data["detalle"].lower()
    assert not RelacionPadreEstudiante.objects.filter(estudiante=estudiante, padre_perfil_id=501).exists()
    assert not any(ev["tipo"] == "relacion_padre_estudiante.creada" for _, ev in eventos_publicados)


@pytest.mark.django_db
def test_vincular_padre_hace_rollback_con_503_si_ms_cuidadores_no_responde_y_permite_reintento(
    fake_cuidadores_client,
    eventos_publicados,
):
    estudiante = _crear_estudiante()
    fake_cuidadores_client.error = CuidadoresServicioError("ms-cuidadores no respondió.")
    client = _cliente_admin()

    resp_fallo = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp_fallo.status_code == 503
    assert not RelacionPadreEstudiante.objects.filter(estudiante=estudiante, padre_perfil_id=501).exists()
    assert not any(ev["tipo"] == "relacion_padre_estudiante.creada" for _, ev in eventos_publicados)

    # Al recuperarse ms-cuidadores, reintentar crea el vínculo y el pase titular sin 409 espurio.
    fake_cuidadores_client.error = None
    resp_ok = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp_ok.status_code == 201
    assert RelacionPadreEstudiante.objects.filter(
        estudiante=estudiante, padre_perfil_id=501, vigente=True
    ).exists()


@pytest.mark.django_db
def test_reactivar_vinculo_hace_rollback_si_ms_cuidadores_falla(fake_cuidadores_client):
    estudiante = _crear_estudiante()
    relacion = RelacionPadreEstudiante.objects.create(
        institucion_id=1,
        padre_perfil_id=501,
        estudiante=estudiante,
        vigente=False,
    )
    fake_cuidadores_client.error = CuidadoresServicioError("caído")
    client = _cliente_admin()

    resp = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp.status_code == 503
    relacion.refresh_from_db()
    assert relacion.vigente is False


@pytest.mark.django_db
def test_vincular_padre_falla_cerrado_503_sin_configuracion_de_ms_cuidadores(settings):
    settings.MS_CUIDADORES_URL = ""
    settings.INTERNAL_SERVICE_TOKEN = ""
    set_cuidadores_client(None)
    assert isinstance(get_cuidadores_client(), CuidadoresNoDisponibleClient)

    estudiante = _crear_estudiante()
    client = _cliente_admin()
    resp = client.post(
        URL_RELACIONES,
        {"padre_perfil_id": 501, "estudiante_id": estudiante.pk},
        format="json",
    )
    assert resp.status_code == 503
    assert not RelacionPadreEstudiante.objects.filter(estudiante=estudiante, padre_perfil_id=501).exists()


@pytest.mark.parametrize("status_code", [200, 201])
def test_http_cuidadores_client_envia_token_interno_y_solo_ids(status_code):
    http = _FakeHttp(response=_FakeResponse(status_code, '{"id": 9, "es_titular": true}'))
    client = HttpCuidadoresClient(
        "http://ms-cuidadores:8000/",
        "token-interno-de-prueba-con-al-menos-32-caracteres",
        timeout=7.5,
        http=http,
    )

    resultado = client.autorizar_titular(institucion_id=3, estudiante_id=42, perfil_id=501)
    assert resultado == {"id": 9, "es_titular": True}
    assert len(http.calls) == 1
    call = http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://ms-cuidadores:8000/api/v1/cuidadores/internos/titulares/"
    assert call["redirect"] is False
    assert call["headers"]["X-Internal-Service-Token"] == "token-interno-de-prueba-con-al-menos-32-caracteres"
    assert json.loads(call["body"].decode("utf-8")) == {
        "institucion_id": 3,
        "estudiante_id": 42,
        "perfil_id": 501,
    }


def test_http_cuidadores_client_mapea_409_a_conflicto_con_detalle_o_respaldo():
    http_detalle = _FakeHttp(response=_FakeResponse(409, '{"detalle": "Padre bloqueado."}'))
    client = HttpCuidadoresClient("http://ms-cuidadores:8000", "t" * 32, http=http_detalle)
    with pytest.raises(TitularConflictoError, match="Padre bloqueado"):
        client.autorizar_titular(institucion_id=1, estudiante_id=2, perfil_id=3)

    http_roto = _FakeHttp(response=_FakeResponse(409, "no-json"))
    client_roto = HttpCuidadoresClient("http://ms-cuidadores:8000", "t" * 32, http=http_roto)
    with pytest.raises(TitularConflictoError):
        client_roto.autorizar_titular(institucion_id=1, estudiante_id=2, perfil_id=3)


@pytest.mark.parametrize(
    "response,exc",
    [
        (_FakeResponse(302, "{}"), None),
        (_FakeResponse(400, '{"detalle": "invalido"}'), None),
        (_FakeResponse(401, '{"detalle": "sin token"}'), None),
        (_FakeResponse(403, '{"detalle": "prohibido"}'), None),
        (_FakeResponse(404, '{"detalle": "no existe"}'), None),
        (_FakeResponse(500, "{}"), None),
        (_FakeResponse(503, "{}"), None),
        (_FakeResponse(200, "no-es-json"), None),
        (_FakeResponse(200, '["lista"]'), None),
        (None, urllib3.exceptions.MaxRetryError(None, "/")),
        (None, OSError("conexion rechazada")),
    ],
)
def test_http_cuidadores_client_falla_cerrado_ante_errores_y_respuestas_inesperadas(response, exc):
    http = _FakeHttp(response=response, exc=exc)
    client = HttpCuidadoresClient("http://ms-cuidadores:8000", "t" * 32, http=http)
    with pytest.raises(CuidadoresServicioError):
        client.autorizar_titular(institucion_id=1, estudiante_id=2, perfil_id=3)


def test_get_cuidadores_client_exige_url_y_token_interno(settings):
    set_cuidadores_client(None)

    settings.MS_CUIDADORES_URL = "http://ms-cuidadores:8000"
    settings.INTERNAL_SERVICE_TOKEN = ""
    assert isinstance(get_cuidadores_client(), CuidadoresNoDisponibleClient)

    settings.MS_CUIDADORES_URL = ""
    settings.INTERNAL_SERVICE_TOKEN = "a" * 32
    assert isinstance(get_cuidadores_client(), CuidadoresNoDisponibleClient)

    settings.MS_CUIDADORES_URL = "http://ms-cuidadores:8000"
    settings.INTERNAL_SERVICE_TOKEN = "a" * 32
    client = get_cuidadores_client()
    assert isinstance(client, HttpCuidadoresClient)


def test_settings_rechaza_internal_service_token_corto(settings):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PYTHONPATH": os.pathsep.join((str(REPO_ROOT), str(SERVICIO_DIR))),
        "DJANGO_SECRET_KEY": "test-secret-key",
        "DB_NAME": "db_estudiantes",
        "DB_USER": "usr_estudiantes",
        "DB_PASSWORD": "test-password",
        "DB_HOST": "localhost",
        "JWT_PUBLIC_KEY": settings.JWT_PUBLIC_KEY,
        "FERNET_KEY": settings.FERNET_KEY,
        "REDIS_URL": "redis://127.0.0.1:6399/0",
        "RABBITMQ_URL": "amqp://127.0.0.1:5699/",
        "INTERNAL_SERVICE_TOKEN": "corto",
    }
    res = subprocess.run(
        [sys.executable, "-c", "import config.settings"],
        cwd=SERVICIO_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "INTERNAL_SERVICE_TOKEN" in res.stderr
