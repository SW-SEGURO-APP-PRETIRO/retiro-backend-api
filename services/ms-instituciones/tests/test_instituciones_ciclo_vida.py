"""Pruebas de dominio y seguridad para ms-instituciones (#16, #17, #22)."""
from datetime import time

import pytest
from django.apps import apps
from rest_framework.test import APIClient

from instituciones.models import Curso, Institucion, Puerta
from instituciones.services import set_provisionador_cuenta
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


def test_health_y_schema_openapi():
    client = APIClient()
    resp_health = client.get("/health")
    assert resp_health.status_code == 200
    assert resp_health.json() == {"estado": "ok", "servicio": "ms-instituciones"}

    _auth(client, rol="ADMIN_SISTEMA")
    resp_schema = client.get("/schema/?format=json")
    assert resp_schema.status_code == 200
    assert "/api/v1/instituciones/" in resp_schema.json()["paths"]


def test_postulacion_publica_nace_pendiente_con_valores_por_defecto_y_sin_exponer_contrasena(eventos_publicados):
    client = APIClient()
    payload = _payload_postulacion()
    resp = client.post("/api/v1/instituciones/", payload, format="json")
    assert resp.status_code == 201

    data = resp.json()
    assert data["estado"] == "PENDIENTE"
    assert data["zona_horaria"] == "America/Guayaquil"
    assert data["retencion_foto_entrega_dias"] == 90
    assert data["holgura_minutos"] == 30
    assert "contrasena" not in str(data)
    assert "clave-segura" not in str(data)

    assert len(eventos_publicados) == 1
    cola, evento = eventos_publicados[0]
    assert cola == "audit.events"
    assert evento["version"] == "1.0"
    assert evento["event_id"]
    assert evento["categoria"] == "TECNICA"
    assert evento["tipo"] == "institucion.estado"
    assert "clave-segura" not in str(evento)


def test_postulacion_rechaza_ruc_cedula_y_contrasenas_debiles():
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
        "password123",
        "mi-admin-clave-extra",
        "super-Horizonte-123",
    ]:
        resp_pw = client.post(
            "/api/v1/instituciones/",
            _payload_postulacion(admin_escolar={"contrasena": clave_invalida}),
            format="json",
        )
        assert resp_pw.status_code == 400


def test_postulacion_y_aprobacion_integran_provisionador_sin_verificacion_previa():
    llamadas = []

    class FakeProvisionador:
        def registrar_postulante(self, *, institucion, admin_escolar):
            llamadas.append(("registrar", institucion.pk, admin_escolar["contrasena"]))
            return 77

        def activar_postulante(self, *, institucion):
            llamadas.append(("activar", institucion.pk, institucion.estado))

    set_provisionador_cuenta(FakeProvisionador())
    client = APIClient()

    resp = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp.status_code == 201
    inst_id = resp.json()["id"]
    assert resp.json()["creada_por_id"] == 77

    _auth(client, sub="99", rol="ADMIN_SISTEMA", step_up=True)
    resp_aprobar = client.post(f"/api/v1/instituciones/{inst_id}/aprobar/", {}, format="json")
    assert resp_aprobar.status_code == 200
    assert llamadas == [
        ("registrar", inst_id, "clave-segura-sin-datos-obvios"),
        ("activar", inst_id, "ACTIVA"),
    ]


def test_pendientes_y_ciclo_estado_exigen_admin_sistema_y_step_up():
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

    # ADMIN_ESCOLAR no puede listar pendientes
    _auth(client, sub="50", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)
    assert client.get("/api/v1/instituciones/pendientes/").status_code == 403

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

    # Aprobar de nuevo da 409
    assert client.post(f"/api/v1/instituciones/{inst.pk}/aprobar/", {}, format="json").status_code == 409

    # Suspender sin step_up da 403; con step_up sin motivo da 400; con motivo da 200
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=False)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Mora"}, format="json").status_code == 403

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "   "}, format="json").status_code == 400
    resp_susp = client.post(f"/api/v1/instituciones/{inst.pk}/suspender/", {"motivo": "Incumplimiento"}, format="json")
    assert resp_susp.status_code == 200
    assert resp_susp.json()["estado"] == "SUSPENDIDA"
    assert resp_susp.json()["motivo_estado"] == "Incumplimiento"

    # Reactivar sin step_up da 403; con step_up da 200
    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=False)
    assert client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json").status_code == 403

    _auth(client, sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp_react = client.post(f"/api/v1/instituciones/{inst.pk}/reactivar/", {}, format="json")
    assert resp_react.status_code == 200
    assert resp_react.json()["estado"] == "ACTIVA"
    assert resp_react.json()["motivo_estado"] == ""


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

    # ADMIN_ESCOLAR inst1 elimina su curso y su puerta
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst1.pk)
    assert client.delete(f"/api/v1/instituciones/cursos/{curso_id}/").status_code == 204
    assert client.delete(f"/api/v1/instituciones/puertas/{puerta_id}/").status_code == 204
    assert Curso.objects.filter(pk=curso_id).count() == 0
    assert Puerta.objects.filter(pk=puerta_id).count() == 0


def test_rechaza_jti_revocado_refresh_token_y_rol_fuera_de_lista(fake_redis):
    client = APIClient()

    # Token revocado en Redis -> 401
    jti = _auth(client, rol="ADMIN_SISTEMA")
    fake_redis.sadd("jti_revocados", jti)
    assert client.get("/api/v1/instituciones/").status_code == 401

    # Refresh token enviado como Bearer -> 401
    _auth(client, rol="ADMIN_SISTEMA", token_type="refresh")
    assert client.get("/api/v1/instituciones/").status_code == 401

    # Rol fuera de la lista cerrada RS-18 -> 401
    _auth(client, rol="SUPERADMIN_INVENTADO")
    assert client.get("/api/v1/instituciones/pendientes/").status_code == 401


def test_degradacion_segura_si_rabbitmq_falla(monkeypatch):
    def _boom(*args, **kwargs):
        raise ConnectionError("RabbitMQ no disponible")

    monkeypatch.setattr("instituciones.eventos.publicar", _boom)
    client = APIClient()
    resp = client.post("/api/v1/instituciones/", _payload_postulacion(), format="json")
    assert resp.status_code == 201
    assert Institucion.objects.count() == 1
