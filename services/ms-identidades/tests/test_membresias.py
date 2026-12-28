from datetime import time

import logging

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from identidades import services
from identidades.models import MembresiaInstitucion
from identidades.services import (
    ConflictoMembresia,
    MembresiaNoEncontrada,
    PermisoDenegado,
    ReautenticacionRequerida,
    alta_membresia,
    desactivar_membresia,
    reactivar_membresia,
)
from shared import event_bus
from tests.conftest import OTRO_PLANTEL, PLANTEL, actor, crear_membresia, crear_perfil

pytestmark = pytest.mark.django_db

JORNADA = {"puerta_id": 3, "hora_inicio": time(7), "hora_fin": time(14), "dias_semana": [5, 1, 2, 3, 4]}


def _operaciones(membresia_id):
    return [
        lambda quien: alta_membresia(quien, usuario_id=20, rol="CUIDADOR_FIJO"),
        lambda quien: desactivar_membresia(quien, membresia_id),
        lambda quien: reactivar_membresia(quien, membresia_id),
    ]


# --- Quién puede ---


@pytest.mark.parametrize("indice", [0, 1, 2])
def test_las_tres_operaciones_exigen_step_up(admin, indice):
    objetivo = crear_membresia(30, "PADRE")
    with pytest.raises(ReautenticacionRequerida):
        _operaciones(objetivo.pk)[indice](actor(step_up=False))


@pytest.mark.parametrize("indice", [0, 1, 2])
@pytest.mark.parametrize("rol", ["PADRE", "GUARDIA", "CUIDADOR_FIJO", "ADMIN_SISTEMA"])
def test_otros_roles_no_gestionan_membresias(admin, indice, rol):
    objetivo = crear_membresia(30, "PADRE")
    institucion_id = None if rol == "ADMIN_SISTEMA" else PLANTEL
    with pytest.raises(PermisoDenegado):
        _operaciones(objetivo.pk)[indice](actor(rol=rol, institucion_id=institucion_id))


def test_un_admin_desactivado_con_token_vigente_no_puede_operar(admin):
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    with pytest.raises(PermisoDenegado):
        alta_membresia(actor(11), usuario_id=20, rol="CUIDADOR_FIJO")


def test_un_admin_de_otro_plantel_no_puede_operar_en_este(admin):
    crear_membresia(11, "ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    with pytest.raises(PermisoDenegado):
        alta_membresia(actor(11), usuario_id=20, rol="CUIDADOR_FIJO")


def test_no_se_toca_ni_se_revela_una_membresia_de_otro_plantel(admin):
    ajena = crear_membresia(30, "PADRE", institucion_id=OTRO_PLANTEL)
    with pytest.raises(MembresiaNoEncontrada):
        desactivar_membresia(admin, ajena.pk)
    with pytest.raises(MembresiaNoEncontrada):
        reactivar_membresia(admin, ajena.pk)
    ajena.refresh_from_db()
    assert ajena.estado == "ACTIVA"


# --- Alta ---


def test_alta_toma_el_plantel_del_token(admin):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
    assert (membresia.institucion_id, membresia.estado) == (PLANTEL, "ACTIVA")


def test_alta_de_guardia_guarda_puerta_y_jornada(admin):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="GUARDIA", **JORNADA)
    membresia.refresh_from_db()
    assert membresia.puerta_id == 3
    assert (membresia.hora_inicio, membresia.hora_fin) == (time(7), time(14))
    assert membresia.dias_semana == "1,2,3,4,5"


@pytest.mark.parametrize(
    "cambio, campo",
    [
        ({"puerta_id": None}, "puerta_id"),
        ({"hora_inicio": None}, "hora_inicio"),
        ({"hora_fin": None}, "hora_fin"),
        ({"hora_fin": time(7)}, "hora_fin"),
        ({"hora_fin": time(6)}, "hora_fin"),
        ({"dias_semana": []}, "dias_semana"),
        ({"dias_semana": [1, 1]}, "dias_semana"),
        ({"dias_semana": [0]}, "dias_semana"),
        ({"dias_semana": [8]}, "dias_semana"),
    ],
)
def test_alta_de_guardia_con_jornada_invalida(admin, cambio, campo):
    crear_perfil(20)
    with pytest.raises(ValidationError) as error:
        alta_membresia(admin, usuario_id=20, rol="GUARDIA", **{**JORNADA, **cambio})
    assert campo in error.value.message_dict


def test_alta_con_jornada_en_un_rol_que_no_es_guardia(admin):
    crear_perfil(20)
    with pytest.raises(ValidationError):
        alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO", **JORNADA)


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "OTRO", ""])
def test_alta_con_rol_no_permitido(admin, rol):
    crear_perfil(20)
    with pytest.raises(ValidationError) as error:
        alta_membresia(admin, usuario_id=20, rol=rol)
    assert "rol" in error.value.message_dict


def test_alta_exige_perfil(admin):
    with pytest.raises(ValidationError) as error:
        alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
    assert "usuario_id" in error.value.message_dict


def test_alta_de_padre_exige_foto_del_documento(admin):
    crear_perfil(20)
    with pytest.raises(ValidationError) as error:
        alta_membresia(admin, usuario_id=20, rol="PADRE")
    assert "foto_documento_key" in error.value.message_dict

    crear_perfil(21, foto_documento_key="perfiles/21.enc")
    assert alta_membresia(admin, usuario_id=21, rol="PADRE").pk


def test_alta_repetida_es_conflicto(admin):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
    with pytest.raises(ConflictoMembresia):
        alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
    desactivar_membresia(admin, membresia.pk)
    with pytest.raises(ConflictoMembresia, match="reactivarla"):
        alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")


# --- Baja, reactivación y último administrador ---


def test_baja_y_reactivacion(admin):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="GUARDIA", **JORNADA)
    with pytest.raises(ConflictoMembresia):
        reactivar_membresia(admin, membresia.pk)

    desactivar_membresia(admin, membresia.pk)
    membresia.refresh_from_db()
    assert membresia.estado == "INACTIVA"
    with pytest.raises(ConflictoMembresia):
        desactivar_membresia(admin, membresia.pk)

    reactivar_membresia(admin, membresia.pk)
    membresia.refresh_from_db()
    assert (membresia.estado, membresia.puerta_id) == ("ACTIVA", 3)


def test_reactivar_padre_sin_foto_no_se_permite(admin):
    crear_perfil(20)
    membresia = crear_membresia(20, "PADRE", estado="INACTIVA")
    with pytest.raises(ValidationError):
        reactivar_membresia(admin, membresia.pk)


def test_no_se_desactiva_al_ultimo_admin_activo(admin):
    # Ni uno inactivo del plantel ni uno activo de otro plantel cuentan.
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    crear_membresia(12, "ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    propia = MembresiaInstitucion.objects.get(usuario_id=10)
    with pytest.raises(ConflictoMembresia):
        desactivar_membresia(admin, propia.pk)
    propia.refresh_from_db()
    assert propia.estado == "ACTIVA"


def test_con_varios_admins_activos_se_puede_desactivar_uno(admin):
    crear_perfil(11)
    segundo = alta_membresia(admin, usuario_id=11, rol="ADMIN_ESCOLAR")
    assert desactivar_membresia(admin, segundo.pk).estado == "INACTIVA"


# --- Carreras en el alta ---


def test_alta_simultanea_de_la_misma_membresia_es_conflicto(admin, monkeypatch):
    crear_perfil(20)
    crear_membresia(20, "CUIDADOR_FIJO")
    # Otra petición la creó entre la consulta previa y el INSERT.
    monkeypatch.setattr(services, "_membresia_existente", lambda *datos: None)
    with pytest.raises(ConflictoMembresia):
        alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")


def test_otro_error_de_la_base_no_se_responde_como_conflicto(admin, monkeypatch):
    crear_perfil(20)

    def falla(self, *args, **kwargs):
        raise IntegrityError("ck_membresia_jornada_guardia")

    monkeypatch.setattr(MembresiaInstitucion, "save", falla)
    with pytest.raises(IntegrityError):
        alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")


# --- Evento membresia.desactivada ---


@pytest.fixture
def eventos(monkeypatch):
    publicados = []
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: publicados.append(evento))
    return publicados


def test_desactivar_publica_el_evento_solo_al_confirmar(admin, eventos, django_capture_on_commit_callbacks):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="GUARDIA", **JORNADA)
    with django_capture_on_commit_callbacks() as pendientes:
        desactivar_membresia(admin, membresia.pk, ip_origen="190.12.3.4")
    assert eventos == []
    for publicar in pendientes:
        publicar()
    assert eventos == [
        {
            "categoria": "OPERATIVA",
            "tipo": "membresia.desactivada",
            "institucion_id": PLANTEL,
            "actor_id": 10,
            "ip_origen": "190.12.3.4",
            "detalle": {"membresia_id": membresia.pk, "usuario_id": 20, "rol": "GUARDIA"},
        }
    ]


def test_ninguna_otra_operacion_publica_el_evento(admin, eventos, django_capture_on_commit_callbacks):
    crear_perfil(20)
    crear_perfil(21)
    propia = MembresiaInstitucion.objects.get(usuario_id=10)
    inactiva = crear_membresia(21, "CUIDADOR_FIJO", estado="INACTIVA")
    with django_capture_on_commit_callbacks(execute=True):
        membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
        with pytest.raises(ConflictoMembresia):
            desactivar_membresia(admin, propia.pk)
        with pytest.raises(ReautenticacionRequerida):
            desactivar_membresia(actor(step_up=False), membresia.pk)
        with pytest.raises(ConflictoMembresia):
            desactivar_membresia(admin, inactiva.pk)
        reactivar_membresia(admin, inactiva.pk)
    assert eventos == []


def test_si_la_transaccion_se_revierte_no_publica(admin, eventos, django_capture_on_commit_callbacks):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            desactivar_membresia(admin, membresia.pk)
            raise RuntimeError
    membresia.refresh_from_db()
    assert (membresia.estado, eventos) == ("ACTIVA", [])


def test_el_evento_llega_a_audit_events(admin, monkeypatch, django_capture_on_commit_callbacks):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
    enviados = []
    monkeypatch.setattr(event_bus, "publicar", lambda cola, evento: enviados.append((cola, evento)))
    with django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, membresia.pk)
    # Las dos copias de revocación están en test_avisos.py.
    [evento] = [evento for cola, evento in enviados if cola == "audit.events"]
    assert (evento["tipo"], evento["resultado"]) == ("membresia.desactivada", "EXITO")
    assert evento["institucion_id"] == PLANTEL
    assert evento["detalle"]["membresia_id"] == membresia.pk


def test_si_rabbitmq_falla_la_baja_se_mantiene(admin, monkeypatch, caplog, django_capture_on_commit_callbacks):
    crear_perfil(20)
    membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")

    def sin_rabbitmq(cola, evento):
        raise ConnectionError("sin conexión")

    monkeypatch.setattr(event_bus, "publicar", sin_rabbitmq)
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, membresia.pk)
    membresia.refresh_from_db()
    assert membresia.estado == "INACTIVA"
    assert "membresia.desactivada" in caplog.text
