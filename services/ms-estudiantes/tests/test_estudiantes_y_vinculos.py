"""Pruebas de padrón estudiantil y vínculos legales padre-estudiante (#24, #25, #30)."""
from datetime import date, timedelta
import os
from pathlib import Path
import subprocess
import sys

import pytest
from django.apps import apps
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from estudiantes.instituciones_client import set_instituciones_client
from estudiantes.models import Estudiante, RelacionPadreEstudiante
from tests.conftest import emitir_jwt, generar_png_bytes

pytestmark = pytest.mark.django_db


def _auth(client: APIClient, **jwt_kwargs) -> str:
    token, jti = emitir_jwt(**jwt_kwargs)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return jti


def _payload_estudiante(**overrides):
    base = {
        "cedula": "1710034065",
        "nombres": "Lucía",
        "apellidos": "Mendoza",
        "fecha_nacimiento": "2016-05-14",
        "curso_id": 3,
        "hora_salida_especial": "12:15:00",
    }
    base.update(overrides)
    return base


def test_modelo_cumple_er_sin_matricula_parentesco_ni_fk_externa():
    modelos = {m.__name__ for m in apps.get_app_config("estudiantes").get_models()}
    assert modelos == {"Estudiante", "RelacionPadreEstudiante"}

    campos_est = {f.name for f in Estudiante._meta.fields}
    assert "codigo_matricula" not in campos_est
    assert "matricula" not in campos_est
    assert not Estudiante._meta.get_field("curso_id").is_relation

    campos_rel = {f.name for f in RelacionPadreEstudiante._meta.fields}
    assert "parentesco" not in campos_rel
    assert not RelacionPadreEstudiante._meta.get_field("padre_perfil_id").is_relation


def test_debug_desactivado_por_defecto(settings):
    assert settings.DEBUG is False

    repo_root = Path(__file__).resolve().parents[3]
    service_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("DJANGO_DEBUG", None)
    env.update(
        {
            "PYTHONPATH": os.pathsep.join((str(service_dir), str(repo_root))),
            "DJANGO_SECRET_KEY": "check-default-debug",
            "DB_NAME": "db_estudiantes",
            "DB_USER": "usr_estudiantes",
            "DB_PASSWORD": "test-only-password",
            "DB_HOST": "localhost",
            "JWT_PUBLIC_KEY": settings.JWT_PUBLIC_KEY,
            "FERNET_KEY": settings.FERNET_KEY,
            "REDIS_URL": "redis://127.0.0.1:6399/0",
            "RABBITMQ_URL": "amqp://guest:guest@127.0.0.1:5672/",
        }
    )
    res = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from config import settings as s; "
                "assert s.DEBUG is False; "
                "assert s.DATABASES['default']['OPTIONS']['extra_params'] == 'Encrypt=yes;TrustServerCertificate=no'"
            ),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    env_ca = dict(env, DB_SERVER_CERTIFICATE="/etc/ssl/certs/sqlserver-ca.pem")
    res_ca = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from config import settings as s; "
                "assert s.DATABASES['default']['OPTIONS']['extra_params'] == "
                "'Encrypt=yes;TrustServerCertificate=no;ServerCertificate=/etc/ssl/certs/sqlserver-ca.pem'"
            ),
        ],
        env=env_ca,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ca.returncode == 0, res_ca.stderr


def test_health_y_schema_openapi():
    client = APIClient()
    resp_health = client.get("/health")
    assert resp_health.status_code == 200
    assert resp_health.json() == {"estado": "ok", "servicio": "ms-estudiantes"}

    _auth(client, rol="ADMIN_ESCOLAR", institucion_id=1)
    resp_schema = client.get("/schema/?format=json")
    assert resp_schema.status_code == 200
    assert "/api/v1/estudiantes/" in resp_schema.json()["paths"]


@pytest.mark.parametrize("rol_prohibido", ["ADMIN_SISTEMA", "GUARDIA", "CUIDADOR_FIJO"])
def test_roles_no_autorizados_reciben_403_en_todos_los_endpoints(rol_prohibido):
    client = APIClient()
    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Mateo",
        apellidos="Pérez",
        fecha_nacimiento=date(2017, 3, 10),
        curso_id=1,
    )
    rel = RelacionPadreEstudiante.objects.create(institucion_id=1, padre_perfil_id=55, estudiante=est)

    inst_id = None if rol_prohibido == "ADMIN_SISTEMA" else 1
    _auth(client, sub="9", rol=rol_prohibido, institucion_id=inst_id, step_up=True)

    assert client.get("/api/v1/estudiantes/").status_code == 403
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").status_code == 403
    assert client.get("/api/v1/estudiantes/sin-representante/").status_code == 403
    assert client.get(f"/api/v1/estudiantes/{est.pk}/").status_code == 403
    assert client.patch(f"/api/v1/estudiantes/{est.pk}/", {"nombres": "X"}, format="json").status_code == 403
    assert client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 403
    assert client.get("/api/v1/estudiantes/relaciones-padre-estudiante/").status_code == 403
    assert (
        client.post(
            "/api/v1/estudiantes/relaciones-padre-estudiante/",
            {"padre_perfil_id": 56, "estudiante_id": est.pk},
            format="json",
        ).status_code
        == 403
    )
    assert client.post(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel.pk}/revocar/").status_code == 403


def test_rechaza_jti_revocado_refresh_token_y_rol_fuera_de_lista(fake_redis):
    from shared.jwt_auth import clave_jti_revocado

    client = APIClient()

    jti = _auth(client, rol="ADMIN_ESCOLAR", institucion_id=1)
    fake_redis.set(clave_jti_revocado(jti), "1")
    assert client.get("/api/v1/estudiantes/").status_code == 401

    _auth(client, rol="ADMIN_ESCOLAR", institucion_id=1, token_type="refresh")
    assert client.get("/api/v1/estudiantes/").status_code == 401

    _auth(client, rol="ROL_DESCONOCIDO", institucion_id=1)
    assert client.get("/api/v1/estudiantes/").status_code == 401


def test_crud_estudiante_filtros_paginacion_y_body_no_cambia_claims(eventos_publicados):
    client = APIClient()
    _auth(client, sub="12", rol="ADMIN_ESCOLAR", institucion_id=1)

    # Body malicioso intenta suplantar institucion_id, rol, usuario_id y foto_key
    resp = client.post(
        "/api/v1/estudiantes/",
        _payload_estudiante(
            institucion_id=999,
            rol="ADMIN_SISTEMA",
            usuario_id=888,
            foto_key="clave/inyectada.fernet",
        ),
        format="json",
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["institucion_id"] == 1
    assert data["foto_key"] is None
    assert data["estado"] == "ACTIVO"
    est_id = data["id"]

    # Duplicado de cédula en misma institución -> 409
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").status_code == 409

    # Cédula inválida y fecha futura -> 400
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(cedula="1710034060"), format="json").status_code == 400
    manana = (date.today() + timedelta(days=1)).isoformat()
    assert (
        client.post(
            "/api/v1/estudiantes/",
            _payload_estudiante(cedula="0926687856", fecha_nacimiento=manana),
            format="json",
        ).status_code
        == 400
    )

    # Misma cédula en institución 2 sí es permitida; aislamiento impide ver alumno de inst 1
    _auth(client, sub="22", rol="ADMIN_ESCOLAR", institucion_id=2)
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").status_code == 201
    assert client.get(f"/api/v1/estudiantes/{est_id}/").status_code == 404
    assert client.patch(f"/api/v1/estudiantes/{est_id}/", {"nombres": "Hack"}, format="json").status_code == 404

    # Filtros y paginación siempre activa en institución 1 (incluso sin ?page)
    _auth(client, sub="12", rol="ADMIN_ESCOLAR", institucion_id=1)
    resp_filtrado = client.get("/api/v1/estudiantes/?q=Mendoza&curso_id=3&estado=ACTIVO").json()
    assert resp_filtrado["count"] == 1
    assert len(resp_filtrado["results"]) == 1
    assert client.get("/api/v1/estudiantes/?q=Inexistente").json()["results"] == []
    resp_page = client.get("/api/v1/estudiantes/?page=1")
    assert resp_page.status_code == 200
    assert resp_page.json()["count"] == 1
    assert len(resp_page.json()["results"]) == 1

    # Editar horario especial e ignorar intentos de alterar institucion_id
    resp_patch = client.patch(
        f"/api/v1/estudiantes/{est_id}/",
        {"hora_salida_especial": "13:00:00", "curso_id": 5, "institucion_id": 2},
        format="json",
    )
    assert resp_patch.status_code == 200
    assert resp_patch.json()["institucion_id"] == 1
    assert resp_patch.json()["curso_id"] == 5
    assert resp_patch.json()["hora_salida_especial"] == "13:00:00"
    assert any(ev["tipo"] == "estudiante.creado" for _, ev in eventos_publicados)


def test_rechaza_curso_id_de_otra_institucion_o_inexistente_en_alta_y_edicion():
    client = APIClient()
    _auth(client, sub="12", rol="ADMIN_ESCOLAR", institucion_id=1)

    # Curso 201 pertenece solo a la institución 2 -> 400
    resp_otro = client.post("/api/v1/estudiantes/", _payload_estudiante(curso_id=201), format="json")
    assert resp_otro.status_code == 400
    assert Estudiante.objects.count() == 0

    # Curso inexistente -> 400
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(curso_id=9999), format="json").status_code == 400

    # Crear en curso válido (3) y tratar de editar hacia curso ajeno (201) -> 400 sin modificar BD
    est_id = client.post("/api/v1/estudiantes/", _payload_estudiante(curso_id=3), format="json").json()["id"]
    assert client.patch(f"/api/v1/estudiantes/{est_id}/", {"curso_id": 201}, format="json").status_code == 400
    assert Estudiante.objects.get(pk=est_id).curso_id == 3


def test_institucion_suspendida_bloquea_consultas_y_descarga_de_foto(
    fake_instituciones_client,
    fake_redis,
):
    from estudiantes.permissions import limpiar_cache_institucion_activa

    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    est_id = client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").json()["id"]
    resp_foto = client.put(
        f"/api/v1/estudiantes/{est_id}/foto-documento/",
        {"foto": SimpleUploadedFile("doc.png", generar_png_bytes(), content_type="image/png")},
        format="multipart",
    )
    assert resp_foto.status_code == 200
    assert client.get(f"/api/v1/estudiantes/{est_id}/foto-documento/").status_code == 200

    # Incluso con caché ACTIVA caliente, Redis instituciones_suspendidas bloquea de inmediato -> 403
    fake_redis.sadd("instituciones_suspendidas", "1")
    assert client.get("/api/v1/estudiantes/").status_code == 403
    assert client.get(f"/api/v1/estudiantes/{est_id}/foto-documento/").status_code == 403

    # Al limpiar Redis y expirar la caché, si ms-instituciones dice SUSPENDIDA -> 403
    fake_redis.srem("instituciones_suspendidas", "1")
    limpiar_cache_institucion_activa()
    fake_instituciones_client.estados[1] = "SUSPENDIDA"
    assert client.get("/api/v1/estudiantes/").status_code == 403
    assert client.get(f"/api/v1/estudiantes/{est_id}/").status_code == 403
    assert client.get(f"/api/v1/estudiantes/{est_id}/foto-documento/").status_code == 403


def test_fallo_ms_instituciones_responde_503_fail_closed(monkeypatch):
    set_instituciones_client(None)
    monkeypatch.setattr(settings, "MS_INSTITUCIONES_URL", "")
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    assert client.get("/api/v1/estudiantes/").status_code == 503
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").status_code == 503


def test_inactivar_estudiante_exige_step_up_y_elimina_foto_cifrada(fake_storage, eventos_publicados):
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=False)

    # No puede crear directamente INACTIVO sin step_up
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(estado="INACTIVO"), format="json").status_code == 403

    est_id = client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").json()["id"]

    resp_foto = client.put(
        f"/api/v1/estudiantes/{est_id}/foto-documento/",
        {"foto": SimpleUploadedFile("doc.png", generar_png_bytes(), content_type="image/png")},
        format="multipart",
    )
    assert resp_foto.status_code == 200
    foto_key = resp_foto.json()["foto_key"]
    assert foto_key in fake_storage.objetos

    # Inactivar sin step_up -> 403 y foto sigue intacta
    assert client.patch(f"/api/v1/estudiantes/{est_id}/", {"estado": "INACTIVO"}, format="json").status_code == 403
    assert foto_key in fake_storage.objetos

    # Inactivar con step_up -> 200, borra objeto de storage y limpia foto_key
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    resp_inact = client.patch(f"/api/v1/estudiantes/{est_id}/", {"estado": "INACTIVO"}, format="json")
    assert resp_inact.status_code == 200
    assert resp_inact.json()["estado"] == "INACTIVO"
    assert resp_inact.json()["foto_key"] is None
    assert foto_key not in fake_storage.objetos
    assert any(ev["tipo"] == "estudiante.inactivado" for _, ev in eventos_publicados)


def test_acciones_step_up_revierten_si_falla_publicacion_auditoria(monkeypatch, fake_storage):
    def _boom(*args, **kwargs):
        raise ConnectionError("RabbitMQ caído")

    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    est_id = client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json").json()["id"]
    foto_key = client.put(
        f"/api/v1/estudiantes/{est_id}/foto-documento/",
        {"foto": SimpleUploadedFile("doc.png", generar_png_bytes(), content_type="image/png")},
        format="multipart",
    ).json()["foto_key"]
    rel_id = client.post(
        "/api/v1/estudiantes/relaciones-padre-estudiante/",
        {"padre_perfil_id": 501, "estudiante_id": est_id},
        format="json",
    ).json()["id"]

    monkeypatch.setattr("shared.event_bus.publicar", _boom)

    # Inactivar estudiante falla cerrado -> 503, sigue ACTIVO y foto intacta
    assert client.patch(f"/api/v1/estudiantes/{est_id}/", {"estado": "INACTIVO"}, format="json").status_code == 503
    est = Estudiante.objects.get(pk=est_id)
    assert est.estado == Estudiante.Estado.ACTIVO
    assert est.foto_key == foto_key
    assert foto_key in fake_storage.objetos

    # Borrar foto falla cerrado -> 503 y foto intacta
    assert client.delete(f"/api/v1/estudiantes/{est_id}/foto-documento/").status_code == 503
    assert Estudiante.objects.get(pk=est_id).foto_key == foto_key
    assert foto_key in fake_storage.objetos

    # Revocar vínculo falla cerrado -> 503 y vínculo sigue vigente
    assert client.post(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel_id}/revocar/").status_code == 503
    assert client.delete(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel_id}/").status_code == 503
    assert RelacionPadreEstudiante.objects.get(pk=rel_id).vigente is True


def test_vinculos_legales_padre_estudiante_sin_representante_y_revocacion_step_up():
    client = APIClient()
    est1 = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Hijo Uno",
        apellidos="Gómez",
        fecha_nacimiento=date(2016, 1, 1),
        curso_id=1,
    )
    est2 = Estudiante.objects.create(
        institucion_id=1,
        cedula="0926687856",
        nombres="Hijo Dos",
        apellidos="Gómez",
        fecha_nacimiento=date(2018, 2, 2),
        curso_id=2,
    )
    Estudiante.objects.create(
        institucion_id=1,
        cedula="1713175071",
        nombres="Inactivo",
        apellidos="Gómez",
        fecha_nacimiento=date(2015, 3, 3),
        curso_id=2,
        estado=Estudiante.Estado.INACTIVO,
    )

    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=False)
    # Ambos activos sin representante
    sin_rep = client.get("/api/v1/estudiantes/sin-representante/").json()["results"]
    assert [item["id"] for item in sin_rep] == [est2.pk, est1.pk]

    # Vincular padre perfil 501 a est1 (ignora institucion_id malicioso)
    resp_rel = client.post(
        "/api/v1/estudiantes/relaciones-padre-estudiante/",
        {"padre_perfil_id": 501, "estudiante_id": est1.pk, "institucion_id": 99},
        format="json",
    )
    assert resp_rel.status_code == 201
    assert resp_rel.json()["institucion_id"] == 1
    assert resp_rel.json()["vigente"] is True
    rel_id = resp_rel.json()["id"]

    # Duplicado vigente -> 409
    assert (
        client.post(
            "/api/v1/estudiantes/relaciones-padre-estudiante/",
            {"padre_perfil_id": 501, "estudiante_id": est1.pk},
            format="json",
        ).status_code
        == 409
    )

    # Ahora solo est2 está sin representante
    assert [
        item["id"] for item in client.get("/api/v1/estudiantes/sin-representante/").json()["results"]
    ] == [est2.pk]

    # PADRE 501 solo ve a est1 y recibe 403 sobre est2
    _auth(client, sub="51", rol="PADRE", institucion_id=1, perfil_id=501)
    assert [e["id"] for e in client.get("/api/v1/estudiantes/").json()["results"]] == [est1.pk]
    assert client.get(f"/api/v1/estudiantes/{est1.pk}/").status_code == 200
    assert client.get(f"/api/v1/estudiantes/{est2.pk}/").status_code == 403
    assert client.post("/api/v1/estudiantes/relaciones-padre-estudiante/", {"padre_perfil_id": 501, "estudiante_id": est2.pk}, format="json").status_code == 403

    # Otro padre (perfil 999) no ve ningún hijo
    _auth(client, sub="52", rol="PADRE", institucion_id=1, perfil_id=999)
    assert client.get("/api/v1/estudiantes/").json()["results"] == []

    # Revocar vínculo exige step_up=True
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=False)
    assert client.post(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel_id}/revocar/").status_code == 403
    assert client.delete(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel_id}/").status_code == 403

    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    resp_rev = client.post(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel_id}/revocar/")
    assert resp_rev.status_code == 200
    assert resp_rev.json()["vigente"] is False

    # Tras revocar, PADRE 501 ya no ve a est1 ni su detalle, y est1 vuelve a sin-representante
    _auth(client, sub="51", rol="PADRE", institucion_id=1, perfil_id=501)
    assert client.get("/api/v1/estudiantes/").json()["results"] == []
    assert client.get(f"/api/v1/estudiantes/{est1.pk}/").status_code == 403

    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    assert {
        item["id"] for item in client.get("/api/v1/estudiantes/sin-representante/").json()["results"]
    } == {est1.pk, est2.pk}

    # Reactivar vínculo previamente revocado y luego revocar con DELETE
    resp_reactivar = client.post(
        "/api/v1/estudiantes/relaciones-padre-estudiante/",
        {"padre_perfil_id": 501, "estudiante_id": est1.pk},
        format="json",
    )
    assert resp_reactivar.status_code == 201
    assert resp_reactivar.json()["id"] == rel_id
    assert resp_reactivar.json()["vigente"] is True

    assert client.delete(f"/api/v1/estudiantes/relaciones-padre-estudiante/{rel_id}/").status_code == 204
    assert RelacionPadreEstudiante.objects.get(pk=rel_id).vigente is False


def test_paginacion_siempre_activa_y_configurable_desde_settings(monkeypatch):
    monkeypatch.setattr(settings, "ESTUDIANTES_PAGE_SIZE", 2)
    monkeypatch.setattr(settings, "ESTUDIANTES_MAX_PAGE_SIZE", 2)

    for idx, cedula in enumerate(("1710034065", "0926687856", "1713175071"), start=1):
        Estudiante.objects.create(
            institucion_id=1,
            cedula=cedula,
            nombres=f"Alumno {idx}",
            apellidos="Paginado",
            fecha_nacimiento=date(2016, 1, idx),
            curso_id=1,
        )

    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    resp_default = client.get("/api/v1/estudiantes/")
    assert resp_default.status_code == 200
    body = resp_default.json()
    assert body["count"] == 3
    assert len(body["results"]) == 2
    assert body["next"] is not None

    resp_capped = client.get("/api/v1/estudiantes/?page_size=50")
    assert resp_capped.status_code == 200
    assert len(resp_capped.json()["results"]) == 2

    resp_sin_rep = client.get("/api/v1/estudiantes/sin-representante/")
    assert resp_sin_rep.status_code == 200
    assert resp_sin_rep.json()["count"] == 3
    assert len(resp_sin_rep.json()["results"]) == 2


def test_cache_corta_institucion_activa_y_reutilizacion_clientes_http(
    fake_instituciones_client,
    fake_redis,
    monkeypatch,
):
    from estudiantes import permissions as perm_mod
    from estudiantes.identidades_client import (
        HttpIdentidadesClient,
        get_identidades_client,
        set_identidades_client,
    )
    from estudiantes.instituciones_client import HttpInstitucionesClient, get_instituciones_client

    reloj = {"t": 100.0}
    monkeypatch.setattr(perm_mod.time, "monotonic", lambda: reloj["t"])
    monkeypatch.setattr(settings, "INSTITUCION_ACTIVA_CACHE_TTL_SECONDS", 30)

    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    # 2 requests consecutivos reutilizan caché ACTIVA (1 sola llamada HTTP).
    assert client.get("/api/v1/estudiantes/").status_code == 200
    assert client.get("/api/v1/estudiantes/").status_code == 200
    assert fake_instituciones_client.llamadas_estado == 1

    # Al avanzar el reloj más allá del TTL, vuelve a consultar ms-instituciones.
    reloj["t"] += 31.0
    assert client.get("/api/v1/estudiantes/").status_code == 200
    assert fake_instituciones_client.llamadas_estado == 2

    # Si Redis falla al consultar instituciones_suspendidas, omite la caché y valida en vivo.
    original_sismember = fake_redis.sismember

    def _redis_boom(clave: str, valor: str) -> bool:
        if clave == "instituciones_suspendidas":
            raise RuntimeError("Redis caído")
        return original_sismember(clave, valor)

    with monkeypatch.context() as mp:
        mp.setattr(fake_redis, "sismember", _redis_boom)
        assert client.get("/api/v1/estudiantes/").status_code == 200
    assert fake_instituciones_client.llamadas_estado == 3

    # Si Redis marca suspendida con caché caliente, bloquea 403 de inmediato.
    fake_redis.sadd("instituciones_suspendidas", "1")
    assert client.get("/api/v1/estudiantes/").status_code == 403
    assert fake_instituciones_client.llamadas_estado == 3

    # Reutilización de instancias HTTP (HttpInstitucionesClient y HttpIdentidadesClient).
    set_instituciones_client(None)
    set_identidades_client(None)
    monkeypatch.setattr(settings, "MS_INSTITUCIONES_URL", "http://ms-instituciones:8000")
    monkeypatch.setattr(settings, "MS_IDENTIDADES_URL", "http://ms-identidades:8000")
    i1 = get_instituciones_client()
    i2 = get_instituciones_client()
    assert isinstance(i1, HttpInstitucionesClient)
    assert i1 is i2

    id1 = get_identidades_client()
    id2 = get_identidades_client()
    assert isinstance(id1, HttpIdentidadesClient)
    assert id1 is id2


def test_validar_padre_perfil_id_fail_closed_contra_ms_identidades(
    fake_identidades_client,
    monkeypatch,
):
    from estudiantes.identidades_client import IdentidadesServicioError, set_identidades_client

    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Lucía",
        apellidos="Vera",
        fecha_nacimiento=date(2016, 5, 1),
        curso_id=1,
    )
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    # Perfil inexistente -> 400
    assert (
        client.post(
            "/api/v1/estudiantes/relaciones-padre-estudiante/",
            {"padre_perfil_id": 9999, "estudiante_id": est.pk},
            format="json",
        ).status_code
        == 400
    )

    # Perfil válido solo en institución 2 -> 400 desde institución 1
    assert (
        client.post(
            "/api/v1/estudiantes/relaciones-padre-estudiante/",
            {"padre_perfil_id": 701, "estudiante_id": est.pk},
            format="json",
        ).status_code
        == 400
    )

    # Error del servicio ms-identidades -> 503 fail-closed
    def _ident_boom(*_args, **_kwargs):
        raise IdentidadesServicioError("ms-identidades no disponible")

    with monkeypatch.context() as mp:
        mp.setattr(fake_identidades_client, "padre_pertenece_a_institucion", _ident_boom)
        assert (
            client.post(
                "/api/v1/estudiantes/relaciones-padre-estudiante/",
                {"padre_perfil_id": 501, "estudiante_id": est.pk},
                format="json",
            ).status_code
            == 503
        )

    # Sin MS_IDENTIDADES_URL -> 503 fail-closed
    set_identidades_client(None)
    monkeypatch.setattr(settings, "MS_IDENTIDADES_URL", "")
    assert (
        client.post(
            "/api/v1/estudiantes/relaciones-padre-estudiante/",
            {"padre_perfil_id": 501, "estudiante_id": est.pk},
            format="json",
        ).status_code
        == 503
    )
    assert RelacionPadreEstudiante.objects.count() == 0


def test_crear_relacion_captura_integrity_error_como_409(monkeypatch):
    from django.db import IntegrityError

    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Diego",
        apellidos="Mora",
        fecha_nacimiento=date(2016, 6, 1),
        curso_id=1,
    )

    def _race_condition(*_args, **_kwargs):
        raise IntegrityError("UNIQUE constraint failed: uq_relacion_padre_estudiante")

    monkeypatch.setattr(RelacionPadreEstudiante.objects, "create", _race_condition)
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)
    resp = client.post(
        "/api/v1/estudiantes/relaciones-padre-estudiante/",
        {"padre_perfil_id": 501, "estudiante_id": est.pk},
        format="json",
    )
    assert resp.status_code == 409


def test_rechaza_curso_desactivado_en_alta_y_en_cliente_http(fake_instituciones_client, monkeypatch):
    from estudiantes.instituciones_client import HttpInstitucionesClient

    fake_instituciones_client.cursos_inactivos.add((1, 3))
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)
    assert client.post("/api/v1/estudiantes/", _payload_estudiante(curso_id=3), format="json").status_code == 400

    http_client = HttpInstitucionesClient("http://ms-instituciones:8000")
    monkeypatch.setattr(
        http_client,
        "_get_json",
        lambda *_args, **_kwargs: (200, {"id": 3, "institucion_id": 1, "activo": False}),
    )
    assert http_client.curso_pertenece_a_institucion(1, 3, auth_token="tok") is False

    monkeypatch.setattr(
        http_client,
        "_get_json",
        lambda *_args, **_kwargs: (200, {"id": 3, "institucion_id": 1, "activo": True}),
    )
    assert http_client.curso_pertenece_a_institucion(1, 3, auth_token="tok") is True


def test_openapi_foto_documento_usa_format_binary():
    import yaml

    repo_root = Path(__file__).resolve().parents[3]
    spec = yaml.safe_load((repo_root / "contracts" / "openapi-ms-estudiantes.yaml").read_text(encoding="utf-8"))
    foto_prop = spec["components"]["schemas"]["FotoDocumentoUpload"]["properties"]["foto"]
    assert foto_prop["type"] == "string"
    assert foto_prop["format"] == "binary"
    put_content = spec["paths"]["/api/v1/estudiantes/{id}/foto-documento/"]["put"]["requestBody"]["content"]
    assert "multipart/form-data" in put_content


def test_ms_estudiantes_env_example_alineado():
    env_path = Path(__file__).resolve().parents[1] / ".env.example"
    content = env_path.read_text(encoding="utf-8")
    assert "JWT_PUBLIC_KEY_PATH=/run/secrets/jwt_public_key" in content
    assert "FERNET_KEY_PATH=/run/secrets/fernet_key" in content
    assert "/app/shared/keys/" not in content
    assert "guest:guest" not in content
    assert "redis://redis:" not in content
    assert "DB_TRUST_SERVER_CERTIFICATE=false" in content
    assert "MS_IDENTIDADES_URL=" in content


@pytest.mark.parametrize(
    "valor",
    ["170000000²", "²²²²²²²²²²", "171003406¹", "١٧١٠٠٣٤٠٦٥", "", None, 1710034065],
)
def test_validador_cedula_rechaza_digitos_no_ascii_y_valores_invalidos(valor):
    from django.core.exceptions import ValidationError

    from estudiantes.validadores import es_cedula_ec, validar_cedula_ec

    assert es_cedula_ec(valor) is False
    with pytest.raises(ValidationError) as exc_info:
        validar_cedula_ec(valor)
    assert exc_info.value.code == "cedula_invalida"


def test_validador_cedula_acepta_cedulas_validas():
    from estudiantes.validadores import es_cedula_ec, validar_cedula_ec

    for cedula_valida in ("1710034065", "0926687856"):
        assert es_cedula_ec(cedula_valida) is True
        validar_cedula_ec(cedula_valida)


def test_api_rechaza_con_400_cedula_y_filtros_con_digitos_no_ascii():
    client = APIClient()
    _auth(client, sub="12", rol="ADMIN_ESCOLAR", institucion_id=1)

    # POST con cédula que contiene «²» debe responder 400 (issue #65), nunca 500.
    resp_post = client.post(
        "/api/v1/estudiantes/",
        _payload_estudiante(cedula="170000000²"),
        format="json",
    )
    assert resp_post.status_code == 400
    assert "cedula" in resp_post.json()

    # PATCH con cédula que contiene «²» también debe responder 400.
    resp_creado = client.post("/api/v1/estudiantes/", _payload_estudiante(), format="json")
    assert resp_creado.status_code == 201
    est_id = resp_creado.json()["id"]

    resp_patch = client.patch(
        f"/api/v1/estudiantes/{est_id}/",
        {"cedula": "170000000²"},
        format="json",
    )
    assert resp_patch.status_code == 400
    assert "cedula" in resp_patch.json()

    # Parámetros de consulta enteros con «²» deben responder 400, no 500.
    assert client.get("/api/v1/estudiantes/?curso_id=1²").status_code == 400
    assert client.get("/api/v1/estudiantes/relaciones-padre-estudiante/?padre_perfil_id=1²").status_code == 400
    assert client.get("/api/v1/estudiantes/relaciones-padre-estudiante/?estudiante_id=1²").status_code == 400


