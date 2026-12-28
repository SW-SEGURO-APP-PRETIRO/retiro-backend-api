"""Criterios de aceptación del issue #112: horario de los QR configurable por institución.

Verifica de punta a punta:
- `hora_apertura_qr` acepta de 05:00 a 10:00 y nace en 06:00.
- `duracion_anticipada_minutos` acepta de 5 a 30 y nace en 20.
- `margen_previo_minutos` acepta de 0 a 30 y nace en 15.
- Se consultan y cambian en `mi-institucion/`; cambiarlos exige `step_up` y queda en auditoría
  obligatoria (fail-closed con 503 y rollback si RabbitMQ falla).
- Los colegios existentes reciben los valores iniciales al aplicar la migración `0002_horario_qr_institucion`.
"""
from datetime import time

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from rest_framework.test import APIClient

from instituciones.models import Institucion
from tests.conftest import emitir_jwt

pytestmark = pytest.mark.django_db

MI_INSTITUCION_URL = "/api/v1/instituciones/mi-institucion/"


def _cliente(**jwt_kwargs) -> APIClient:
    api = APIClient()
    token, _ = emitir_jwt(**jwt_kwargs)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def _crear_institucion_activa(
    ruc: str = "1790012345001",
    correo: str = "colegio@edu.ec",
    nombre: str = "Colegio Horario QR",
) -> Institucion:
    return Institucion.objects.create(
        nombre=nombre,
        ruc=ruc,
        direccion="Av. Amazonas 100",
        telefono="022555111",
        correo=correo,
        responsable="María López",
        estado=Institucion.Estado.ACTIVA,
        creada_por_id=101,
    )


def test_valores_iniciales_y_consulta_por_roles_en_mi_institucion():
    inst = _crear_institucion_activa()
    assert inst.hora_apertura_qr == time(6, 0)
    assert inst.duracion_anticipada_minutos == 20
    assert inst.margen_previo_minutos == 15

    for rol in ("ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"):
        resp = _cliente(sub="20", rol=rol, institucion_id=inst.pk).get(MI_INSTITUCION_URL)
        assert resp.status_code == 200, rol
        data = resp.json()
        assert data["hora_apertura_qr"] == "06:00:00"
        assert data["duracion_anticipada_minutos"] == 20
        assert data["margen_previo_minutos"] == 15

    assert _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=True).get(MI_INSTITUCION_URL).status_code == 403


@pytest.mark.parametrize(
    "entrada, esperado",
    [
        ("05:00", "05:00:00"),
        ("05:00:00", "05:00:00"),
        ("06:30", "06:30:00"),
        ("07:15:30", "07:15:30"),
        ("10:00", "10:00:00"),
        ("10:00:00", "10:00:00"),
    ],
)
def test_hora_apertura_qr_acepta_rango_05_00_a_10_00(entrada, esperado, eventos_publicados):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    resp = admin.patch(MI_INSTITUCION_URL, {"hora_apertura_qr": entrada}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["hora_apertura_qr"] == esperado

    consulta = admin.get(MI_INSTITUCION_URL)
    assert consulta.status_code == 200
    assert consulta.json()["hora_apertura_qr"] == esperado


@pytest.mark.parametrize(
    "valor_invalido",
    ["04:59", "04:59:59", "10:00:01", "10:01", "23:59", "00:00", "25:00", "", None, "no-es-hora"],
)
def test_hora_apertura_qr_rechaza_fuera_de_rango_o_invalido(valor_invalido):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    resp = admin.patch(MI_INSTITUCION_URL, {"hora_apertura_qr": valor_invalido}, format="json")
    assert resp.status_code == 400, (valor_invalido, resp.status_code, resp.data)
    inst.refresh_from_db()
    assert inst.hora_apertura_qr == time(6, 0)


@pytest.mark.parametrize("valor", [5, 12, 20, 30])
def test_duracion_anticipada_minutos_acepta_rango_5_a_30(valor):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    resp = admin.patch(MI_INSTITUCION_URL, {"duracion_anticipada_minutos": valor}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["duracion_anticipada_minutos"] == valor
    inst.refresh_from_db()
    assert inst.duracion_anticipada_minutos == valor


@pytest.mark.parametrize("valor_invalido", [4, 31, 0, -1, None, True, False, "veinte"])
def test_duracion_anticipada_minutos_rechaza_fuera_de_rango(valor_invalido):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    resp = admin.patch(MI_INSTITUCION_URL, {"duracion_anticipada_minutos": valor_invalido}, format="json")
    assert resp.status_code == 400, (valor_invalido, resp.status_code, resp.data)
    inst.refresh_from_db()
    assert inst.duracion_anticipada_minutos == 20


@pytest.mark.parametrize("valor", [0, 1, 15, 30])
def test_margen_previo_minutos_acepta_rango_0_a_30(valor):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    resp = admin.patch(MI_INSTITUCION_URL, {"margen_previo_minutos": valor}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["margen_previo_minutos"] == valor
    inst.refresh_from_db()
    assert inst.margen_previo_minutos == valor


@pytest.mark.parametrize("valor_invalido", [-1, 31, 45, None, True, False, "quince"])
def test_margen_previo_minutos_rechaza_fuera_de_rango(valor_invalido):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    resp = admin.patch(MI_INSTITUCION_URL, {"margen_previo_minutos": valor_invalido}, format="json")
    assert resp.status_code == 400, (valor_invalido, resp.status_code, resp.data)
    inst.refresh_from_db()
    assert inst.margen_previo_minutos == 15


@pytest.mark.parametrize(
    "payload",
    [
        {"hora_apertura_qr": "07:00"},
        {"duracion_anticipada_minutos": 25},
        {"margen_previo_minutos": 10},
        {"nombre": "Cambio Mezclado", "hora_apertura_qr": "07:00"},
        {"nombre": "Cambio Mezclado", "duracion_anticipada_minutos": 10},
        {"nombre": "Cambio Mezclado", "margen_previo_minutos": 5},
    ],
)
def test_cambiar_horario_qr_exige_step_up(payload, eventos_publicados):
    inst = _crear_institucion_activa()
    admin_sin_step_up = _cliente(sub="10", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=False)

    resp = admin_sin_step_up.patch(MI_INSTITUCION_URL, payload, format="json")
    assert resp.status_code == 403
    inst.refresh_from_db()
    assert inst.nombre == "Colegio Horario QR"
    assert inst.hora_apertura_qr == time(6, 0)
    assert inst.duracion_anticipada_minutos == 20
    assert inst.margen_previo_minutos == 15
    assert eventos_publicados == []


@pytest.mark.parametrize("rol", ["PADRE", "GUARDIA", "CUIDADOR_FIJO", "ADMIN_SISTEMA"])
def test_solo_admin_escolar_puede_cambiar_horario_qr(rol):
    inst = _crear_institucion_activa()
    inst_id = None if rol == "ADMIN_SISTEMA" else inst.pk
    cliente = _cliente(sub="25", rol=rol, institucion_id=inst_id, step_up=True)

    resp = cliente.patch(
        MI_INSTITUCION_URL,
        {"hora_apertura_qr": "07:00", "duracion_anticipada_minutos": 10, "margen_previo_minutos": 5},
        format="json",
    )
    assert resp.status_code == 403
    inst.refresh_from_db()
    assert inst.hora_apertura_qr == time(6, 0)
    assert inst.duracion_anticipada_minutos == 20
    assert inst.margen_previo_minutos == 15


def test_cambiar_horario_qr_con_step_up_audita_y_no_afecta_otro_plantel(eventos_publicados):
    inst1 = _crear_institucion_activa(ruc="1790012345001", correo="uno@edu.ec", nombre="Plantel Uno")
    inst2 = _crear_institucion_activa(ruc="1790012345002", correo="dos@edu.ec", nombre="Plantel Dos")
    admin = _cliente(sub="44", rol="ADMIN_ESCOLAR", institucion_id=inst1.pk, step_up=True)

    resp = admin.patch(
        MI_INSTITUCION_URL,
        {
            "hora_apertura_qr": "05:30",
            "duracion_anticipada_minutos": 25,
            "margen_previo_minutos": 0,
            "institucion_id": inst2.pk,
        },
        format="json",
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["hora_apertura_qr"] == "05:30:00"
    assert resp.json()["duracion_anticipada_minutos"] == 25
    assert resp.json()["margen_previo_minutos"] == 0

    inst1.refresh_from_db()
    inst2.refresh_from_db()
    assert (inst1.hora_apertura_qr, inst1.duracion_anticipada_minutos, inst1.margen_previo_minutos) == (
        time(5, 30),
        25,
        0,
    )
    assert (inst2.hora_apertura_qr, inst2.duracion_anticipada_minutos, inst2.margen_previo_minutos) == (
        time(6, 0),
        20,
        15,
    )

    assert len(eventos_publicados) == 1
    cola, evento = eventos_publicados[0]
    assert cola == "audit.events"
    assert evento["institucion_id"] == inst1.pk
    assert evento["categoria"] == "OPERATIVA"
    assert evento["tipo"] == "institucion.actualizada"
    assert evento["actor_id"] == 44
    assert evento["resultado"] == "EXITO"
    assert evento["detalle"]["institucion_id"] == inst1.pk
    assert evento["detalle"]["campos_actualizados"] == [
        "duracion_anticipada_minutos",
        "hora_apertura_qr",
        "margen_previo_minutos",
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"hora_apertura_qr": "08:00"},
        {"duracion_anticipada_minutos": 10},
        {"margen_previo_minutos": 25},
    ],
)
def test_cambiar_horario_qr_revierte_con_503_si_falla_auditoria_en_rabbitmq(payload, monkeypatch):
    inst = _crear_institucion_activa()
    admin = _cliente(sub="44", rol="ADMIN_ESCOLAR", institucion_id=inst.pk, step_up=True)

    def _boom(*args, **kwargs):
        raise ConnectionError("RabbitMQ caído")

    monkeypatch.setattr("shared.event_bus.publicar", _boom)

    resp = admin.patch(MI_INSTITUCION_URL, payload, format="json")
    assert resp.status_code == 503
    inst.refresh_from_db()
    assert inst.hora_apertura_qr == time(6, 0)
    assert inst.duracion_anticipada_minutos == 20
    assert inst.margen_previo_minutos == 15


@pytest.mark.django_db(transaction=True)
def test_migracion_asigna_valores_iniciales_a_colegios_existentes():
    """Simula un colegio creado en 0001_initial y verifica los valores iniciales tras 0002."""
    executor = MigrationExecutor(connection)
    estado_anterior = [("instituciones", "0001_initial")]
    estado_nuevo = [("instituciones", "0002_horario_qr_institucion")]

    executor.migrate(estado_anterior)
    try:
        apps_anteriores = executor.loader.project_state(estado_anterior).apps
        InstitucionAntigua = apps_anteriores.get_model("instituciones", "Institucion")
        existente = InstitucionAntigua.objects.create(
            nombre="Colegio Existente",
            ruc="1790012345001",
            direccion="Av. 10 de Agosto",
            telefono="022000111",
            correo="existente@colegio.ec",
            responsable="Carlos Pérez",
            estado="ACTIVA",
        )

        executor = MigrationExecutor(connection)
        executor.migrate(estado_nuevo)
        apps_nuevas = executor.loader.project_state(estado_nuevo).apps
        InstitucionNueva = apps_nuevas.get_model("instituciones", "Institucion")
        migrada = InstitucionNueva.objects.get(pk=existente.pk)

        assert migrada.hora_apertura_qr == time(6, 0)
        assert migrada.duracion_anticipada_minutos == 20
        assert migrada.margen_previo_minutos == 15
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(estado_nuevo)
