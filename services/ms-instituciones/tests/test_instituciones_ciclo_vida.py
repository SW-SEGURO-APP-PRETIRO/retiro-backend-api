"""Pruebas de dominio y seguridad para ms-instituciones (#16, #17, #22)."""
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.auth.hashers import check_password
from rest_framework.test import APIClient

from instituciones.models import Curso, Institucion, Puerta
from instituciones.services import ProvisionadorCuentaError, set_provisionador_cuenta
from tests.conftest import emitir_jwt

pytestmark = pytest.mark.django_db


def _payload_postulacion(**overrides):
    base = {
        "nombre": "Unidad Educativa Horizonte",
        "ruc": "1790012345001",
        "direccion": "Av. Amazonas N12-34",
        "telefono": "022345678",
        "correo": "contacto@horizonte.edu.ec",
        "responsable": "María López",
        "admin_escolar": {
            "correo": "admin@horizonte.edu.ec",
            "cedula": "1710034065",
            "nombres": "María",
            "apellidos": "López",
            "telefono": "0991234567",
            "contrasena": "clave-segura-sin-datos-obvios",
        },
    }
    if "admin_escolar" in overrides:
        base["admin_escolar"] = {**base["admin_escolar"], **overrides.pop("admin_escolar")}
    base.update(overrides)
    return base


def _auth(client: APIClient, **jwt_kwargs) -> str:
    token, jti = emitir_jwt(**jwt_kwargs)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return jti


def test_modelo_cumple_er_sin_token_verificacion_ni_campos_eliminados():
    modelos = {m.__name__ for m in apps.get_app_config("instituciones").get_models()}
    assert modelos == {"Institucion", "Curso", "Puerta"}

    campos_curso = {f.name for f in Curso._meta.fields}
    assert "grado" not in campos_curso
    assert "paralelo" not in campos_curso
    assert "hora_salida" in campos_curso


def test_debug_desactivado_por_defecto(settings):
    assert settings.DEBUG is False

    repo_root = Path(__file__).resolve().parents[3]
    service_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("DJANGO_DEBUG", None)
    env.update(
        {
            "PYTHONPATH": f"{service_dir}:{repo_root}",
            "DJANGO_SECRET_KEY": "check-default-debug",
            "DB_NAME": "db_instituciones",
            "DB_USER": "usr_instituciones",
            "DB_PASSWORD": "test-only-password",
            "DB_HOST": "localhost",
            "JWT_PUBLIC_KEY": settings.JWT_PUBLIC_KEY,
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
    assert resp_health.json() == {"estado": "ok", "servicio": "ms-instituciones"}

    _auth(client, rol="ADMIN_SISTEMA")
    resp_schema = client.get("/schema/?format=json")
    assert resp_schema.status_code == 200
    assert "/api/v1/instituciones/" in resp_schema.json()["paths"]


def test_postulacion_publica_nace_pendiente_con_valores_por_defecto_y_sin_exponer_contrasena(
    eventos_publicados,
    provisionador_en_memoria,
):
    client = APIClient()
    payload = _payload_postulacion()
    resp = client.post("/api/v1/instituciones/", payload, format="json")
    assert resp.status_code == 201

    data = resp.json()
    assert data["estado"] == "PENDIENTE"
    assert data["zona_horaria"] == "America/Guayaquil"
    assert data["retencion_foto_entrega_dias"] == 90
    assert data["holgura_minutos"] == 30
    assert data["hora_apertura_qr"] == "06:00:00"
    assert data["duracion_anticipada_minutos"] == 20
    assert data["margen_previo_minutos"] == 15
    assert data["creada_por_id"] == 101
    assert "contrasena" not in str(data)
    assert "clave-segura" not in str(data)

    registro = provisionador_en_memoria.registros[data["id"]]
    assert registro["estado"] == "PENDIENTE"
    assert registro["contrasena_temporal"] is False

    assert len(eventos_publicados) == 1
    cola, evento = eventos_publicados[0]
    assert cola == "audit.events"
    assert evento["version"] == "1.0"
    assert evento["event_id"]
    assert evento["categoria"] == "TECNICA"
    assert evento["tipo"] == "institucion.estado"
    assert "clave-segura" not in str(evento)


def test_postulacion_rechaza_ruc_cedula_y_politica_contrasena_completa():
    client = APIClient()

    resp_ruc = client.post("/api/v1/instituciones/", _payload_postulacion(ruc="9990012345000"), format="json")
    assert resp_ruc.status_code == 400

    resp_ced = client.post(
        "/api/v1/instituciones/",
        _payload_postulacion(admin_escolar={"cedula": "1710034060"}),
        format="json",
    )
    assert resp_ced.status_code == 400

    for clave_invalida in [
        "corta123",
        "password12",
        "password123",
        "12345678901",
        "qwerty12345",
        "administrador1",
        "princess12",
        "dragon1234",
        "contraseña12",
        "mi-admin-clave-extra",
        "super-Horizonte-123",
    ]:
        resp_pw = client.post(
            "/api/v1/instituciones/",
            _payload_postulacion(admin_escolar={"contrasena": clave_invalida}),
            format="json",
        )
        assert resp_pw.status_code == 400, f"Debió rechazar contraseña débil: {clave_invalida}"

    # Normaliza tildes y mayúsculas al buscar el nombre del plantel y la parte local del correo
    payload_tildes = _payload_postulacion(
        nombre="Unidad Educativa San José",
        admin_escolar={
            "correo": "josé.garcía@colegio.ec",
            "contrasena": "mi-jose-clave-segura",
        },
    )
    assert client.post("/api/v1/instituciones/", payload_tildes, format="json").status_code == 400

    payload_correo_tilde = _payload_postulacion(
        nombre="Unidad Educativa Central",
        admin_escolar={
            "correo": "josé.garcía@colegio.ec",
            "contrasena": "clave-garcia-2026",
        },
    )
    assert client.post("/api/v1/instituciones/", payload_correo_tilde, format="json").status_code == 400

    # Frase de paso de 10-64 caracteres sin exigir mayúsculas, dígitos ni símbolos sí es válida
    payload_valida = _payload_postulacion(
        nombre="Unidad Educativa San José",
        admin_escolar={
            "correo": "directiva@colegio.ec",
            "contrasena": "arbol verde rio nube",
        },
    )
    assert client.post("/api/v1/instituciones/", payload_valida, format="json").status_code == 201


def test_postulacion_y_aprobacion_persisten_hash_argon2id_y_activan_mismo_secreto(provisionador_en_memoria):
    client = APIClient()
    clave_elegida = "clave-segura-sin-datos-obvios"

    resp = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp.status_code == 201
    inst_id = resp.json()["id"]
    creada_por_id = resp.json()["creada_por_id"]
    assert creada_por_id is not None

    registro = provisionador_en_memoria.registros[inst_id]
    assert "contrasena" not in registro
    assert registro["contrasena_temporal"] is False
    assert registro["estado"] == "PENDIENTE"

    match = re.match(r"^argon2\$argon2id\$v=\d+\$m=(\d+),t=(\d+),p=(\d+)\$", registro["password_hash"])
    assert match is not None
    memoria, iteraciones, paralelismo = (int(g) for g in match.groups())
    assert memoria >= 19456
    assert iteraciones >= 2
    assert paralelismo >= 1
    assert check_password(clave_elegida, registro["password_hash"])

    _auth(client, sub="99", rol="ADMIN_SISTEMA", step_up=True)
    resp_aprobar = client.post(f"/api/v1/instituciones/{inst_id}/aprobar/", {}, format="json")
    assert resp_aprobar.status_code == 200
    assert registro["estado"] == "ACTIVA"
    assert registro["usuario_id"] == creada_por_id
    assert check_password(clave_elegida, registro["password_hash"])


def test_postulacion_y_aprobacion_fallan_cerrado_sin_provisionador_o_con_error(monkeypatch):
    client = APIClient()

    # Sin provisionador ni MS_AUTH_URL configurado -> 503 y cero filas creadas
    set_provisionador_cuenta(None)
    monkeypatch.setattr(settings, "MS_AUTH_URL", "")
    resp_sin_prov = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp_sin_prov.status_code == 503
    assert Institucion.objects.count() == 0

    # Provisionador que falla o devuelve None -> 503 y rollback de Institucion
    class ProvisionadorRoto:
        def registrar_postulante(self, *, institucion, admin_escolar):
            raise ProvisionadorCuentaError("ms-auth caído")

        def activar_postulante(self, *, institucion):
            raise ProvisionadorCuentaError("ms-auth caído")

    set_provisionador_cuenta(ProvisionadorRoto())
    assert client.post("/api/v1/instituciones/", _payload_postulacion(), format="json").status_code == 503
    assert Institucion.objects.count() == 0

    class ProvisionadorNulo:
        def registrar_postulante(self, *, institucion, admin_escolar):
            return None

        def activar_postulante(self, *, institucion):
            return None

    set_provisionador_cuenta(ProvisionadorNulo())
    assert client.post("/api/v1/instituciones/", _payload_postulacion(), format="json").status_code == 503
    assert Institucion.objects.count() == 0

    # Aprobar sin provisionador disponible -> 503 y permanece PENDIENTE
    inst = Institucion.objects.create(
        nombre="Colegio Sin Activar",
        ruc="1790012345005",
        direccion="Calle 5",
        telefono="022555555",
        correo="sinactivar@colegio.ec",
        responsable="Luis Pérez",
        creada_por_id=88,
    )
    set_provisionador_cuenta(None)
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE


def test_pendientes_y_ciclo_estado_exigen_admin_sistema_y_step_up(
    eventos_publicados,
    fake_redis,
    provisionador_en_memoria,
):
    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Central",
        ruc="1790012345001",
        direccion="Calle 1",
        telefono="022111222",
        correo="central@colegio.ec",
        responsable="Carlos Ruiz",
        creada_por_id=50,
    )
    provisionador_en_memoria.registros[inst.pk] = {
        "usuario_id": 50,
        "correo": "admin@central.ec",
        "password_hash": "argon2$argon2id$v=19$m=102400,t=2,p=8$dummy",
        "contrasena_temporal": False,
        "estado": "PENDIENTE",
    }

    # ADMIN_ESCOLAR no puede listar pendientes ni operar mientras esté PENDIENTE
    _auth(client, sub="50", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)
    assert client.get("/api/v1/instituciones/pendientes/").status_code == 403
    assert client.get("/api/v1/instituciones/mi-institucion/").status_code == 403
    assert client.get(f"/api/v1/instituciones/{inst.pk}/").status_code == 403

    # ADMIN_SISTEMA sin step_up ve pendientes pero no aprueba ni suspende
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=False)
    resp_pend = client.get("/api/v1/instituciones/pendientes/")
    assert resp_pend.status_code == 200
    assert len(resp_pend.json()) == 1
    assert resp_pend.json()[0]["creada_por_id"] == 50
    assert "resuelta_por_id" in resp_pend.json()[0]
    assert "motivo_estado" in resp_pend.json()[0]

    assert client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json").status_code == 403
    assert client.post(f"/api/v1/instituciones/{inst.pk}/rechazar/", {"motivo": "No"}, format="json").status_code == 403

    # ADMIN_SISTEMA con step_up=True aprueba, suspende y reactiva
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp_ok = client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json")
    assert resp_ok.status_code == 200
    assert resp_ok.json()["estado"] == "ACTIVA"
    assert resp_ok.json()["resuelta_por_id"] == 1
    assert resp_ok.json()["resuelta_en"] is not None
    assert not fake_redis.sismember("instituciones_suspendidas", str(inst.pk))

    # Aprobar de nuevo da 409
    assert client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json").status_code == 409

    # Suspender sin step_up da 403; con step_up sin motivo da 400; con motivo da 200 y emite revocación
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=False)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Mora"}, format="json").status_code == 403

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "   "}, format="json").status_code == 400
    resp_susp = client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Incumplimiento"}, format="json")
    assert resp_susp.status_code == 200
    assert resp_susp.json()["estado"] == "SUSPENDIDA"
    assert resp_susp.json()["motivo_estado"] == "Incumplimiento"
    assert fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    assert any(
        cola == "auth.revocaciones" and ev["institucion_id"] == inst.pk and ev["revocar_tokens"] is True
        for cola, ev in eventos_publicados
    )

    # Mientras la institución esté SUSPENDIDA, ADMIN_ESCOLAR recibe 403 en todas las rutas escolares
    _auth(client, sub="50", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)
    assert client.get("/api/v1/instituciones/mi-institucion/").status_code == 403
    assert client.patch("/api/v1/instituciones/mi-institucion/", {"nombre": "X"}, format="json").status_code == 403
    assert client.get("/api/v1/instituciones/cursos/").status_code == 403
    assert client.get("/api/v1/instituciones/puertas/").status_code == 403
    assert client.get(f"/api/v1/instituciones/{inst.pk}/").status_code == 403

    # ADMIN_SISTEMA sigue pudiendo consultar la institución suspendida
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=False)
    assert client.get(f"/api/v1/instituciones/{inst.pk}/").status_code == 200
    assert client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json").status_code == 403

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp_react = client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json")
    assert resp_react.status_code == 200
    assert resp_react.json()["estado"] == "ACTIVA"
    assert resp_react.json()["motivo_estado"] == ""
    assert not fake_redis.sismember("instituciones_suspendidas", str(inst.pk))

    # Tras reactivar, ADMIN_ESCOLAR vuelve a tener acceso
    _auth(client, sub="50", rol="ADMIN_ESCOLAR", institucion_id=inst.pk)
    assert client.get("/api/v1/instituciones/mi-institucion/").status_code == 200


def test_rechazar_exige_motivo_y_bloquea_transicion_invalida():
    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Sur",
        ruc="1790012345002",
        direccion="Sur",
        telefono="022222333",
        correo="sur@colegio.ec",
        responsable="Ana Vega",
    )
    _auth(client, sub="2", rol="ADMIN_SISTEMA", step_up=True)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/rechazar/", {}, format="json").status_code == 400

    resp = client.post(f"/api/v1/instituciones/{inst.pk}/rechazar/", {"motivo": "RUC no coincide"}, format="json")
    assert resp.status_code == 200
    assert resp.json()["estado"] == "RECHAZADA"
    assert resp.json()["motivo_estado"] == "RUC no coincide"
    assert client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json").status_code == 409


def test_acciones_step_up_revierten_si_falla_publicacion_en_rabbitmq(monkeypatch, provisionador_en_memoria):
    def _boom(*args, **kwargs):
        raise ConnectionError("RabbitMQ caído")

    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Falla Bus",
        ruc="1790012345006",
        direccion="Dir 6",
        telefono="022666666",
        correo="fallabus@colegio.ec",
        responsable="Resp Bus",
        estado=Institucion.Estado.PENDIENTE,
        creada_por_id=66,
    )
    provisionador_en_memoria.registros[inst.pk] = {
        "usuario_id": 66,
        "correo": "admin@fallabus.ec",
        "password_hash": "argon2$argon2id$v=19$m=102400,t=2,p=8$dummy",
        "contrasena_temporal": False,
        "estado": "PENDIENTE",
    }

    monkeypatch.setattr("shared.event_bus.publicar", _boom)
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)

    assert client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE
    assert provisionador_en_memoria.registros[inst.pk]["estado"] == "PENDIENTE"
    assert provisionador_en_memoria.llamadas_activar == []

    assert client.post(f"/api/v1/instituciones/{inst.pk}/rechazar/", {"motivo": "No"}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE

    inst.estado = Institucion.Estado.ACTIVA
    inst.save(update_fields=["estado"])
    assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Mora"}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.ACTIVA

    inst.estado = Institucion.Estado.SUSPENDIDA
    inst.save(update_fields=["estado"])
    assert client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.SUSPENDIDA

    inst.estado = Institucion.Estado.ACTIVA
    inst.save(update_fields=["estado"])
    _auth(client, sub="66", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)
    # Cambiar holgura (con step_up) falla cerrado con 503 y revierte si RabbitMQ cae
    assert (
        client.patch(
            "/api/v1/instituciones/mi-institucion/",
            {"holgura_minutos": 45},
            format="json",
        ).status_code
        == 503
    )
    inst.refresh_from_db()
    assert inst.holgura_minutos == 30

    # Editar nombre (sin step_up) degrada seguro y responde 200
    assert (
        client.patch(
            "/api/v1/instituciones/mi-institucion/",
            {"nombre": "Colegio Degradado"},
            format="json",
        ).status_code
        == 200
    )


def test_mi_institucion_ficha_sin_step_up_retencion_holgura_con_step_up_y_body_inmutable():
    client = APIClient()
    inst1 = Institucion.objects.create(
        nombre="Colegio Uno",
        ruc="1790012345001",
        direccion="Dir 1",
        telefono="022111111",
        correo="uno@colegio.ec",
        responsable="Resp Uno",
        estado=Institucion.Estado.ACTIVA,
    )
    inst2 = Institucion.objects.create(
        nombre="Colegio Dos",
        ruc="1790012345002",
        direccion="Dir 2",
        telefono="022222222",
        correo="dos@colegio.ec",
        responsable="Resp Dos",
        estado=Institucion.Estado.ACTIVA,
    )

    # ADMIN_SISTEMA recibe 403 en mi-institucion y en detalle ajeno solo miembro del plantel entra
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    assert client.get("/api/v1/instituciones/mi-institucion/").status_code == 403
    assert client.patch("/api/v1/instituciones/mi-institucion/", {"nombre": "X"}, format="json").status_code == 403

    # PADRE puede consultar pero no editar
    _auth(client, sub="20", rol="PADRE", institucion_id=inst1.pk)
    assert client.get("/api/v1/instituciones/mi-institucion/").status_code == 200
    assert client.patch("/api/v1/instituciones/mi-institucion/", {"nombre": "X"}, format="json").status_code == 403
    assert client.get(f"/api/v1/instituciones/{inst2.pk}/").status_code == 403

    # ADMIN_ESCOLAR edita 5 campos + zona_horaria SIN step_up e ignora institucion_id/rol/usuario_id del body
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst1.pk, step_up=False)
    resp_ficha = client.patch(
        "/api/v1/instituciones/mi-institucion/",
        {
            "nombre": "Colegio Uno Renovado",
            "ruc": "1790012345009",
            "direccion": "Nueva Dir",
            "telefono": "022999999",
            "responsable": "Nuevo Resp",
            "zona_horaria": "America/Bogota",
            "institucion_id": inst2.pk,
            "rol": "ADMIN_SISTEMA",
            "usuario_id": 999,
            "estado": "SUSPENDIDA",
        },
        format="json",
    )
    assert resp_ficha.status_code == 200
    inst1.refresh_from_db()
    inst2.refresh_from_db()
    assert inst1.nombre == "Colegio Uno Renovado"
    assert inst1.zona_horaria == "America/Bogota"
    assert inst1.estado == "ACTIVA"
    assert inst2.nombre == "Colegio Dos"

    # Retención y holgura sin step_up devuelven 403
    assert (
        client.patch(
            "/api/v1/instituciones/mi-institucion/",
            {"retencion_foto_entrega_dias": 120},
            format="json",
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/v1/instituciones/mi-institucion/",
            {"holgura_minutos": 40},
            format="json",
        ).status_code
        == 403
    )

    # Con step_up=True y rango válido funciona; rango inválido da 400
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst1.pk, step_up=True)
    assert (
        client.patch(
            "/api/v1/instituciones/mi-institucion/",
            {"retencion_foto_entrega_dias": 29},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/v1/instituciones/mi-institucion/",
            {"holgura_minutos": 46},
            format="json",
        ).status_code
        == 400
    )
    resp_seg = client.patch(
        "/api/v1/instituciones/mi-institucion/",
        {"retencion_foto_entrega_dias": 180, "holgura_minutos": 45},
        format="json",
    )
    assert resp_seg.status_code == 200
    assert resp_seg.json()["retencion_foto_entrega_dias"] == 180
    assert resp_seg.json()["holgura_minutos"] == 45


def test_crud_cursos_y_puertas_con_aislamiento_multitenant():
    client = APIClient()
    inst1 = Institucion.objects.create(
        nombre="Colegio A",
        ruc="1790012345001",
        direccion="Dir A",
        telefono="022111111",
        correo="a@colegio.ec",
        responsable="Resp A",
        estado=Institucion.Estado.ACTIVA,
    )
    inst2 = Institucion.objects.create(
        nombre="Colegio B",
        ruc="1790012345002",
        direccion="Dir B",
        telefono="022222222",
        correo="b@colegio.ec",
        responsable="Resp B",
        estado=Institucion.Estado.ACTIVA,
    )

    # ADMIN_SISTEMA recibe 403 en cursos y puertas
    _auth(client, sub="1", rol="ADMIN_SISTEMA")
    assert client.get("/api/v1/instituciones/cursos/").status_code == 403
    assert client.get("/api/v1/instituciones/puertas/").status_code == 403

    # ADMIN_ESCOLAR inst1 crea curso y puerta (ignorando institucion_id del body)
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst1.pk)
    resp_c1 = client.post(
        "/api/v1/instituciones/cursos/",
        {"nombre": "Inicial 1", "hora_salida": "12:30:00", "institucion_id": inst2.pk},
        format="json",
    )
    assert resp_c1.status_code == 201
    assert resp_c1.json()["institucion_id"] == inst1.pk
    curso_id = resp_c1.json()["id"]

    # Duplicado en misma institución da 409
    assert (
        client.post(
            "/api/v1/instituciones/cursos/",
            {"nombre": "Inicial 1", "hora_salida": "13:00:00"},
            format="json",
        ).status_code
        == 409
    )

    # Editar y consultar curso
    resp_c1_patch = client.patch(
        f"/api/v1/instituciones/cursos/{curso_id}/",
        {"hora_salida": "13:15:00", "activo": False},
        format="json",
    )
    assert resp_c1_patch.status_code == 200
    assert resp_c1_patch.json()["hora_salida"] == "13:15:00"
    assert resp_c1_patch.json()["activo"] is False

    resp_p1 = client.post(
        "/api/v1/instituciones/puertas/",
        {"nombre": "Puerta Norte", "institucion_id": inst2.pk},
        format="json",
    )
    assert resp_p1.status_code == 201
    assert resp_p1.json()["institucion_id"] == inst1.pk
    puerta_id = resp_p1.json()["id"]

    # PADRE de inst1 puede listar pero no crear/editar/borrar
    _auth(client, sub="30", rol="PADRE", institucion_id=inst1.pk)
    assert len(client.get("/api/v1/instituciones/cursos/").json()) == 1
    assert len(client.get("/api/v1/instituciones/puertas/").json()) == 1
    assert client.post("/api/v1/instituciones/puertas/", {"nombre": "Otra"}, format="json").status_code == 403

    # ADMIN_ESCOLAR de inst2 no ve ni modifica recursos de inst1 (404), y puede usar mismos nombres en inst2
    _auth(client, sub="20", rol="ADMIN_ESCOLAR", institucion_id=inst2.pk)
    assert client.get(f"/api/v1/instituciones/cursos/{curso_id}/").status_code == 404
    assert client.patch(f"/api/v1/instituciones/cursos/{curso_id}/", {"nombre": "Hack"}, format="json").status_code == 404
    assert client.delete(f"/api/v1/instituciones/cursos/{curso_id}/").status_code == 404
    assert client.get(f"/api/v1/instituciones/puertas/{puerta_id}/").status_code == 404
    assert client.post("/api/v1/instituciones/cursos/", {"nombre": "Inicial 1", "hora_salida": "12:30:00"}, format="json").status_code == 201

    # ADMIN_ESCOLAR inst1 desactiva lógicamente su curso y su puerta (sin borrado físico)
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst1.pk)
    assert client.delete(f"/api/v1/instituciones/cursos/{curso_id}/").status_code == 204
    assert client.delete(f"/api/v1/instituciones/puertas/{puerta_id}/").status_code == 204
    assert Curso.objects.get(pk=curso_id).activo is False
    assert Puerta.objects.get(pk=puerta_id).activa is False


def test_rechaza_jti_revocado_refresh_token_y_rol_fuera_de_lista(fake_redis):
    from shared.jwt_auth import clave_jti_revocado

    client = APIClient()

    # Token revocado en Redis -> 401
    jti = _auth(client, rol="ADMIN_SISTEMA")
    fake_redis.set(clave_jti_revocado(jti), "1")
    assert client.get("/api/v1/instituciones/").status_code == 401

    # Refresh token enviado como Bearer -> 401
    _auth(client, rol="ADMIN_SISTEMA", token_type="refresh")
    assert client.get("/api/v1/instituciones/").status_code == 401

    # Rol fuera de la lista cerrada RS-18 -> 401
    _auth(client, rol="SUPERADMIN_INVENTADO")
    assert client.get("/api/v1/instituciones/pendientes/").status_code == 401


def test_degradacion_segura_si_rabbitmq_falla_en_postulacion(monkeypatch):
    def _boom(*args, **kwargs):
        raise ConnectionError("RabbitMQ no disponible")

    monkeypatch.setattr("shared.event_bus.publicar", _boom)
    client = APIClient()
    resp = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp.status_code == 201
    assert Institucion.objects.count() == 1


def test_aprobar_institucion_compensa_bd_y_redis_si_falla_activar_postulante(
    fake_redis,
    provisionador_en_memoria,
    eventos_publicados,
):
    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Compensa Aprobación",
        ruc="1790012345007",
        direccion="Dir 7",
        telefono="022777777",
        correo="compensa7@colegio.ec",
        responsable="Resp 7",
        estado=Institucion.Estado.PENDIENTE,
        creada_por_id=77,
    )
    provisionador_en_memoria.registros[inst.pk] = {
        "usuario_id": 77,
        "correo": "admin@compensa7.ec",
        "password_hash": "argon2$argon2id$v=19$m=102400,t=2,p=8$dummy",
        "contrasena_temporal": False,
        "estado": "PENDIENTE",
    }
    fake_redis.set(f"institucion:estado:{inst.pk}", "PENDIENTE")
    fake_redis.sadd("instituciones_suspendidas", str(inst.pk))

    def _fallo_activar(*, institucion):
        raise ProvisionadorCuentaError("ms-auth cayó al activar")

    provisionador_en_memoria.activar_postulante = _fallo_activar

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp = client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json")
    assert resp.status_code == 503

    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE
    assert inst.resuelta_por_id is None
    assert inst.resuelta_en is None
    assert fake_redis.get(f"institucion:estado:{inst.pk}") == "PENDIENTE"
    assert fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    assert provisionador_en_memoria.registros[inst.pk]["estado"] == "PENDIENTE"
    assert any(
        ev["tipo"] == "institucion.estado"
        and ev["resultado"] == "FALLO"
        and ev["detalle"].get("accion") == "APROBACION_REVERTIDA"
        for _, ev in eventos_publicados
    )


def test_registrar_institucion_compensa_si_respuesta_invalida_o_falla_guardado(
    monkeypatch,
    provisionador_en_memoria,
):
    client = APIClient()

    # Caso 1: provisionador persiste la cuenta pero devuelve usuario_id inválido -> compensa y 503.
    def _registro_con_id_invalido(*, institucion, admin_escolar):
        provisionador_en_memoria.registros[institucion.pk] = {
            "usuario_id": 501,
            "correo": admin_escolar["correo"],
            "estado": "PENDIENTE",
        }
        return 0

    with monkeypatch.context() as mp:
        mp.setattr(provisionador_en_memoria, "registrar_postulante", _registro_con_id_invalido)
        resp_invalido = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp_invalido.status_code == 503
    assert Institucion.objects.count() == 0
    assert provisionador_en_memoria.registros == {}
    assert len(provisionador_en_memoria.compensaciones) == 1

    # Caso 2: provisionador devuelve usuario_id válido pero falla el save local -> compensa con usuario_id.
    provisionador_en_memoria.compensaciones.clear()
    save_original = Institucion.save

    def _save_controlado(self, *args, **kwargs):
        if kwargs.get("update_fields") == ["creada_por_id"]:
            raise RuntimeError("Fallo de escritura local")
        return save_original(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Institucion, "save", _save_controlado)
        with pytest.raises(RuntimeError, match="Fallo de escritura local"):
            client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")

    assert Institucion.objects.count() == 0
    assert provisionador_en_memoria.registros == {}
    assert len(provisionador_en_memoria.compensaciones) == 1
    assert provisionador_en_memoria.compensaciones[0]["usuario_id"] == 101


def test_suspender_y_reactivar_orden_redis_y_compensacion_auth_revocaciones(
    fake_redis,
    monkeypatch,
    eventos_publicados,
):
    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Orden",
        ruc="1790012345008",
        direccion="Dir 8",
        telefono="022888888",
        correo="orden@colegio.ec",
        responsable="Resp 8",
        estado=Institucion.Estado.ACTIVA,
    )
    fake_redis.set(f"institucion:estado:{inst.pk}", "ACTIVA")
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)

    # Si Redis falla, no se publica auditoría EXITO ni auth.revocaciones y la fila sigue ACTIVA.
    def _redis_boom(*_args, **_kwargs):
        raise RuntimeError("Redis caído")

    with monkeypatch.context() as mp:
        mp.setattr(fake_redis, "set", _redis_boom)
        assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Mora"}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.ACTIVA
    assert eventos_publicados == []

    # Si falla solo auth.revocaciones tras el commit, compensa BD y Redis.
    def _solo_falla_revocacion(cola: str, evento: dict) -> None:
        if cola == "auth.revocaciones":
            raise ConnectionError("Cola auth.revocaciones caída")
        eventos_publicados.append((cola, evento))

    monkeypatch.setattr("shared.event_bus.publicar", _solo_falla_revocacion)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Mora"}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.ACTIVA
    assert fake_redis.get(f"institucion:estado:{inst.pk}") == "ACTIVA"
    assert not fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    assert any(ev["detalle"].get("accion") == "SUSPENSION_REVERTIDA" for _, ev in eventos_publicados)

    inst.estado = Institucion.Estado.SUSPENDIDA
    inst.save(update_fields=["estado"])
    fake_redis.set(f"institucion:estado:{inst.pk}", "SUSPENDIDA")
    fake_redis.sadd("instituciones_suspendidas", str(inst.pk))
    assert client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json").status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.SUSPENDIDA
    assert fake_redis.get(f"institucion:estado:{inst.pk}") == "SUSPENDIDA"
    assert fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    assert any(ev["detalle"].get("accion") == "REACTIVACION_REVERTIDA" for _, ev in eventos_publicados)


def test_http_provisionador_exige_internal_service_token_fail_closed(monkeypatch):
    from instituciones.services import (
        HttpProvisionadorCuenta,
        ProvisionadorNoDisponible,
        get_provisionador_cuenta,
        set_provisionador_cuenta,
    )

    with pytest.raises(ValueError, match="INTERNAL_SERVICE_TOKEN"):
        HttpProvisionadorCuenta("http://ms-auth:8000", internal_token="   ")

    set_provisionador_cuenta(None)
    monkeypatch.setattr(settings, "MS_AUTH_URL", "http://ms-auth:8000")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", "")
    assert isinstance(get_provisionador_cuenta(), ProvisionadorNoDisponible)

    client = APIClient()
    resp = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp.status_code == 503
    assert Institucion.objects.count() == 0

    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", "token-secreto-de-prueba")
    assert isinstance(get_provisionador_cuenta(), HttpProvisionadorCuenta)


def test_emitir_jwt_step_up_dura_300s_y_normal_900s():
    import jwt

    token_step_up, _ = emitir_jwt(rol="ADMIN_SISTEMA", step_up=True)
    claims_step_up = jwt.decode(token_step_up, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    assert claims_step_up["exp"] - claims_step_up["iat"] == 300

    token_normal, _ = emitir_jwt(rol="ADMIN_SISTEMA", step_up=False)
    claims_normal = jwt.decode(token_normal, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    assert claims_normal["exp"] - claims_normal["iat"] == 900


def test_aprobar_institucion_desactiva_postulante_si_falla_tras_activar_en_ms_auth(
    fake_redis,
    provisionador_en_memoria,
    eventos_publicados,
):
    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Timeout Activar",
        ruc="1790012345009",
        direccion="Dir 9",
        telefono="022999999",
        correo="timeout9@colegio.ec",
        responsable="Resp 9",
        estado=Institucion.Estado.PENDIENTE,
        creada_por_id=91,
    )
    provisionador_en_memoria.registros[inst.pk] = {
        "usuario_id": 91,
        "correo": "admin@timeout9.ec",
        "password_hash": "argon2$argon2id$v=19$m=102400,t=2,p=8$dummy",
        "contrasena_temporal": False,
        "estado": "PENDIENTE",
    }
    fake_redis.set(f"institucion:estado:{inst.pk}", "PENDIENTE")
    fake_redis.sadd("instituciones_suspendidas", str(inst.pk))

    def _activa_y_luego_falla(*, institucion):
        # Simula que ms-auth sí alcanzó a activar antes de que ocurra el timeout.
        provisionador_en_memoria.registros[institucion.pk]["estado"] = "ACTIVA"
        raise TimeoutError("Timeout esperando respuesta de ms-auth")

    provisionador_en_memoria.activar_postulante = _activa_y_luego_falla

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp = client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json")
    assert resp.status_code == 503

    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE
    assert fake_redis.get(f"institucion:estado:{inst.pk}") == "PENDIENTE"
    assert fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    assert provisionador_en_memoria.desactivaciones == [
        {"institucion_id": inst.pk, "usuario_id": 91}
    ]
    assert provisionador_en_memoria.registros[inst.pk]["estado"] == "PENDIENTE"
    assert any(
        ev["tipo"] == "institucion.estado"
        and ev["resultado"] == "FALLO"
        and ev["detalle"].get("accion") == "APROBACION_REVERTIDA"
        and ev["detalle"].get("credencial_revertida") is True
        for cola, ev in eventos_publicados
        if cola == "audit.events"
    )


def test_aprobar_institucion_estado_desconocido_si_falla_activar_y_desactivar(
    fake_redis,
    provisionador_en_memoria,
    eventos_publicados,
    caplog,
):
    from instituciones.services import MOTIVO_RECONCILIACION_ACTIVACION

    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Estado Desconocido",
        ruc="1790012345010",
        direccion="Dir 10",
        telefono="022101010",
        correo="desconocido10@colegio.ec",
        responsable="Resp 10",
        estado=Institucion.Estado.PENDIENTE,
        creada_por_id=101,
    )
    provisionador_en_memoria.registros[inst.pk] = {
        "usuario_id": 101,
        "correo": "admin@desconocido10.ec",
        "password_hash": "argon2$argon2id$v=19$m=102400,t=2,p=8$dummy",
        "contrasena_temporal": False,
        "estado": "PENDIENTE",
    }

    def _activa_y_falla(*, institucion):
        provisionador_en_memoria.registros[institucion.pk]["estado"] = "ACTIVA"
        raise ProvisionadorCuentaError("ms-auth cortó conexión tras activar")

    def _falla_desactivar(*, institucion_id, usuario_id=None):
        raise ProvisionadorCuentaError("ms-auth no responde al desactivar")

    provisionador_en_memoria.activar_postulante = _activa_y_falla
    provisionador_en_memoria.desactivar_postulante = _falla_desactivar

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    with caplog.at_level("CRITICAL"):
        resp = client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json")

    assert resp.status_code == 503
    assert "reconciliación" in resp.json()["detalle"].lower()

    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE
    assert inst.motivo_estado == MOTIVO_RECONCILIACION_ACTIVACION
    assert fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    # No se da por revertida la credencial remota.
    assert provisionador_en_memoria.registros[inst.pk]["estado"] == "ACTIVA"
    assert any(
        cola == "auth.revocaciones"
        and ev["accion"] == "COMPENSACION_PENDIENTE"
        and ev["revocar_tokens"] is True
        and ev["institucion_id"] == inst.pk
        for cola, ev in eventos_publicados
    )
    assert any(
        cola == "audit.events"
        and ev["resultado"] == "FALLO"
        and ev["detalle"].get("accion") == "APROBACION_ESTADO_DESCONOCIDO"
        and ev["detalle"].get("credencial_revertida") is False
        and ev["detalle"].get("requiere_reconciliacion") is True
        for cola, ev in eventos_publicados
    )
    assert any("reconciliación" in rec.message.lower() for rec in caplog.records)


def test_rechazar_institucion_compensa_postulante_y_revierte_si_falla(
    fake_redis,
    provisionador_en_memoria,
    eventos_publicados,
    monkeypatch,
):
    client = APIClient()
    inst = Institucion.objects.create(
        nombre="Colegio Rechazo Compensa",
        ruc="1790012345011",
        direccion="Dir 11",
        telefono="022111222",
        correo="rechazo11@colegio.ec",
        responsable="Resp 11",
        estado=Institucion.Estado.PENDIENTE,
        creada_por_id=111,
    )
    provisionador_en_memoria.registros[inst.pk] = {
        "usuario_id": 111,
        "correo": "admin@rechazo11.ec",
        "password_hash": "argon2$argon2id$v=19$m=102400,t=2,p=8$dummy",
        "contrasena_temporal": False,
        "estado": "PENDIENTE",
    }

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)

    # Caso 1: si provisionador no está disponible y hay creada_por_id -> 503 fail-closed sin tocar BD.
    set_provisionador_cuenta(None)
    monkeypatch.setattr(settings, "MS_AUTH_URL", "")
    assert client.post(
        f"/api/v1/instituciones/{inst.pk}/rechazar/",
        {"motivo": "Sin respaldo"},
        format="json",
    ).status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE

    # Caso 2: si falla compensar_postulante -> revierte BD y Redis a PENDIENTE y responde 503.
    set_provisionador_cuenta(provisionador_en_memoria)
    compensar_original = provisionador_en_memoria.compensar_postulante

    def _falla_compensar(**_kwargs):
        raise ProvisionadorCuentaError("ms-auth cayó al compensar")

    provisionador_en_memoria.compensar_postulante = _falla_compensar
    assert client.post(
        f"/api/v1/instituciones/{inst.pk}/rechazar/",
        {"motivo": "Fallo remoto"},
        format="json",
    ).status_code == 503
    inst.refresh_from_db()
    assert inst.estado == Institucion.Estado.PENDIENTE
    assert fake_redis.get(f"institucion:estado:{inst.pk}") == "PENDIENTE"
    assert inst.pk in provisionador_en_memoria.registros
    assert any(
        cola == "audit.events"
        and ev["resultado"] == "FALLO"
        and ev["detalle"].get("accion") == "RECHAZO_REVERTIDO"
        for cola, ev in eventos_publicados
    )

    # Caso 3: compensación exitosa libera la cuenta postulante.
    provisionador_en_memoria.compensar_postulante = compensar_original
    resp_ok = client.post(
        f"/api/v1/instituciones/{inst.pk}/rechazar/",
        {"motivo": "Documentación incompleta"},
        format="json",
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()["estado"] == "RECHAZADA"
    assert inst.pk not in provisionador_en_memoria.registros
    assert provisionador_en_memoria.compensaciones == [
        {"institucion_id": inst.pk, "usuario_id": 111, "correo": None}
    ]


def test_http_provisionador_reutiliza_instancia_y_env_example_alineado(monkeypatch):
    from instituciones.services import (
        HttpProvisionadorCuenta,
        get_provisionador_cuenta,
        set_provisionador_cuenta,
    )

    set_provisionador_cuenta(None)
    monkeypatch.setattr(settings, "MS_AUTH_URL", "http://ms-auth:8000")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_TOKEN", "token-reutilizado")
    c1 = get_provisionador_cuenta()
    c2 = get_provisionador_cuenta()
    assert isinstance(c1, HttpProvisionadorCuenta)
    assert c1 is c2

    env_path = Path(__file__).resolve().parents[1] / ".env.example"
    content = env_path.read_text(encoding="utf-8")
    assert "JWT_PUBLIC_KEY_PATH=/run/secrets/jwt_public_key" in content
    assert "/app/shared/keys/" not in content
    assert "guest:guest" not in content
    assert "redis://redis:" not in content
    assert "DB_TRUST_SERVER_CERTIFICATE=false" in content


@pytest.mark.parametrize(
    "valor",
    ["179000000000²", "²²²²²²²²²²²²²", "179001234500¹", "١٧٩٠٠١٢٣٤٥٠٠١", "", None, 1790012345001],
)
def test_validador_ruc_rechaza_digitos_no_ascii_y_valores_invalidos(valor):
    from django.core.exceptions import ValidationError

    from instituciones.validadores import es_ruc_ec, validar_ruc_ec

    assert es_ruc_ec(valor) is False
    with pytest.raises(ValidationError) as exc_info:
        validar_ruc_ec(valor)
    assert exc_info.value.code == "ruc_invalido"


@pytest.mark.parametrize(
    "valor",
    ["170000000²", "²²²²²²²²²²", "171003406¹", "١٧١٠٠٣٤٠٦٥", "", None, 1710034065],
)
def test_validador_cedula_rechaza_digitos_no_ascii_y_valores_invalidos(valor):
    from django.core.exceptions import ValidationError

    from instituciones.validadores import es_cedula_ec, validar_cedula_ec

    assert es_cedula_ec(valor) is False
    with pytest.raises(ValidationError) as exc_info:
        validar_cedula_ec(valor)
    assert exc_info.value.code == "cedula_invalida"


def test_validadores_instituciones_aceptan_ruc_y_cedula_validos():
    from instituciones.validadores import es_cedula_ec, es_ruc_ec, validar_cedula_ec, validar_ruc_ec

    assert es_ruc_ec("1790012345001") is True
    validar_ruc_ec("1790012345001")
    assert es_cedula_ec("1710034065") is True
    validar_cedula_ec("1710034065")


def test_api_rechaza_con_400_ruc_y_cedula_con_digitos_no_ascii():
    client = APIClient()

    # POST postulación con RUC «179000000000²» -> 400 (issue #65), nunca 500.
    resp_ruc = client.post(
        "/api/v1/instituciones/",
        _payload_postulacion(ruc="179000000000²"),
        format="json",
    )
    assert resp_ruc.status_code == 400
    assert "ruc" in resp_ruc.json()

    # POST postulación con cédula «170000000²» -> 400 (issue #65), nunca 500.
    resp_ced = client.post(
        "/api/v1/instituciones/",
        _payload_postulacion(admin_escolar={"cedula": "170000000²"}),
        format="json",
    )
    assert resp_ced.status_code == 400
    assert "cedula" in resp_ced.json()["admin_escolar"]

    # PATCH mi-institucion con RUC «179000000000²» -> 400, nunca 500.
    inst = Institucion.objects.create(
        nombre="Colegio Prueba ASCII",
        ruc="1790012345001",
        direccion="Av. Patria 100",
        telefono="022000111",
        correo="ascii@colegio.ec",
        responsable="Ana Torres",
        estado=Institucion.Estado.ACTIVA,
    )
    _auth(client, sub="20", rol="ADMIN_ESCOLAR", institucion_id=inst.pk)
    resp_patch = client.patch(
        "/api/v1/instituciones/mi-institucion/",
        {"ruc": "179000000000²"},
        format="json",
    )
    assert resp_patch.status_code == 400
    assert "ruc" in resp_patch.json()


def test_interno_nombre_exige_token_valido_y_falla_cerrado_sin_configurar(settings):
    inst = Institucion.objects.create(
        nombre="Unidad Educativa Montebello",
        ruc="1790012345001",
        direccion="Av. Montebello 100",
        telefono="022123456",
        correo="info@montebello.edu.ec",
        responsable="María López",
        estado=Institucion.Estado.ACTIVA,
    )
    url = f"/api/v1/instituciones/internos/{inst.pk}/nombre/"

    # 1. Sin INTERNAL_SERVICE_TOKEN configurado: no entra nadie (sin cabecera, vacía o con valor).
    settings.INTERNAL_SERVICE_TOKEN = ""
    client = APIClient()
    assert client.get(url).status_code == 401
    assert client.get(url, HTTP_X_INTERNAL_SERVICE_TOKEN="").status_code == 401
    assert client.get(url, HTTP_X_INTERNAL_SERVICE_TOKEN="cualquier-token").status_code == 401

    # 2. Con INTERNAL_SERVICE_TOKEN configurado: rechaza sin token, con token incorrecto y con JWT de usuario.
    token_valido = "token-interno-ms-auth-instituciones-0123456789"
    settings.INTERNAL_SERVICE_TOKEN = token_valido
    assert client.get(url).status_code == 401
    assert client.get(url, HTTP_X_INTERNAL_SERVICE_TOKEN="token-incorrecto").status_code == 401
    assert client.get(url, HTTP_X_INTERNAL_SERVICE_TOKEN="").status_code == 401

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    assert client.get(url).status_code == 401


@pytest.mark.parametrize(
    "estado",
    [
        Institucion.Estado.PENDIENTE,
        Institucion.Estado.ACTIVA,
        Institucion.Estado.SUSPENDIDA,
        Institucion.Estado.RECHAZADA,
    ],
)
def test_interno_nombre_responde_solo_nombre_en_cualquier_estado(settings, estado):
    token_valido = "token-interno-ms-auth-instituciones-0123456789"
    settings.INTERNAL_SERVICE_TOKEN = token_valido

    inst = Institucion.objects.create(
        nombre="Unidad Educativa Montebello",
        ruc="1790012345001",
        direccion="Av. Montebello 100",
        telefono="022123456",
        correo="info@montebello.edu.ec",
        responsable="María López",
        estado=estado,
    )
    client = APIClient()
    resp = client.get(
        f"/api/v1/instituciones/internos/{inst.pk}/nombre/",
        HTTP_X_INTERNAL_SERVICE_TOKEN=token_valido,
    )
    assert resp.status_code == 200
    assert resp.json() == {"nombre": "Unidad Educativa Montebello"}


def test_interno_nombre_devuelve_404_si_institucion_no_existe(settings):
    token_valido = "token-interno-ms-auth-instituciones-0123456789"
    settings.INTERNAL_SERVICE_TOKEN = token_valido

    client = APIClient()
    resp = client.get(
        "/api/v1/instituciones/internos/999999/nombre/",
        HTTP_X_INTERNAL_SERVICE_TOKEN=token_valido,
    )
    assert resp.status_code == 404
    assert "detalle" in resp.json()
