"""`membresia.desactivada` en `auth.revocaciones` y `retiros.revocaciones` (#41, #84).

El aviso se guarda en la misma transacción que la baja y sale al confirmarla. Si RabbitMQ falla,
la baja se mantiene y `enviar_avisos` lo reintenta hasta que salga.
"""
import json
import logging
from datetime import datetime

import pytest
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, transaction

from identidades import avisos
from identidades.management.commands import enviar_avisos
from identidades.models import AvisoPendiente, PerfilPersona
from identidades.services import (
    ConflictoMembresia,
    ReautenticacionRequerida,
    alta_membresia,
    desactivar_membresia,
    reactivar_membresia,
)
from shared import event_bus, marcas_pase
from tests.conftest import PLANTEL, actor, crear_membresia, crear_perfil
from tests.test_api import cliente, redis_falso  # noqa: F401 - redis_falso se activa solo

pytestmark = pytest.mark.django_db

COLAS = ["auth.revocaciones", "retiros.revocaciones"]


@pytest.fixture
def rabbitmq(monkeypatch):
    """Doble de RabbitMQ: guarda lo publicado y puede simular una caída."""

    class Doble:
        caido = False
        enviados: list = []

        def publicar(self, cola, evento):
            if self.caido:
                raise ConnectionError("sin conexión")
            self.enviados.append((cola, evento))
            return evento

        def de_revocacion(self):
            return [(cola, evento) for cola, evento in self.enviados if cola in COLAS]

    doble = Doble()
    doble.enviados = []
    monkeypatch.setattr(event_bus, "publicar", doble.publicar)
    return doble


@pytest.fixture
def padre(admin):
    crear_perfil(20, foto_documento_key="fotos/20.bin")
    return crear_membresia(20, "PADRE")


def _pendientes():
    return [(aviso.cola, json.loads(aviso.cuerpo)) for aviso in AvisoPendiente.objects.order_by("pk")]


def test_la_baja_marca_los_pases_de_ese_plantel(
    admin, padre, rabbitmq, django_capture_on_commit_callbacks, marcas_redis
):
    with django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, padre.pk)
    assert marcas_redis.get(marcas_pase.clave_cuenta(20, PLANTEL))


def test_la_baja_guarda_un_aviso_por_cola_antes_de_confirmar(
    admin, padre, rabbitmq, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks():
        desactivar_membresia(admin, padre.pk)
    assert rabbitmq.enviados == []
    pendientes = _pendientes()
    assert [cola for cola, _ in pendientes] == COLAS
    # Las dos copias son el mismo evento: cada receptor descarta la repetida por `event_id`.
    assert pendientes[0][1] == pendientes[1][1]


def test_el_aviso_lleva_el_formato_acordado_y_solo_ids(admin, padre, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks():
        desactivar_membresia(admin, padre.pk)
    evento = _pendientes()[0][1]
    assert evento == {
        "event_id": evento["event_id"],
        "version": event_bus.VERSION_EVENTO,
        "tipo": "membresia.desactivada",
        "ocurrido_en": evento["ocurrido_en"],
        "institucion_id": PLANTEL,
        "actor_id": 10,
        "membresia_id": padre.pk,
        "usuario_id": 20,
        "perfil_id": PerfilPersona.objects.get(usuario_id=20).pk,
        "rol": "PADRE",
    }
    assert datetime.fromisoformat(evento["ocurrido_en"]).tzinfo is not None
    # `ms-auth` aparta el aviso si un id no es un entero (ni texto ni bool).
    for campo in ("institucion_id", "actor_id", "usuario_id", "membresia_id", "perfil_id"):
        assert type(evento[campo]) is int, campo
    # Sin datos personales: ni cédula, ni nombres, ni foto.
    assert not {"cedula", "nombres", "apellidos", "foto_documento_key", "correo"} & set(evento)


def test_al_confirmar_sale_a_las_dos_colas_y_se_borra(admin, padre, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, padre.pk)
    enviados = rabbitmq.de_revocacion()
    assert [cola for cola, _ in enviados] == COLAS
    assert enviados[0][1]["usuario_id"] == 20
    assert AvisoPendiente.objects.count() == 0


def test_la_revocacion_sale_antes_que_la_auditoria(admin, padre, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, padre.pk)
    assert [cola for cola, _ in rabbitmq.enviados] == [*COLAS, "audit.events"]


def test_si_la_transaccion_se_revierte_no_queda_aviso(admin, padre, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            desactivar_membresia(admin, padre.pk)
            raise RuntimeError
    assert (AvisoPendiente.objects.count(), rabbitmq.enviados) == (0, [])


def test_ninguna_otra_operacion_deja_aviso(admin, rabbitmq, django_capture_on_commit_callbacks):
    crear_perfil(20)
    crear_perfil(21)
    propia = crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    inactiva = crear_membresia(21, "CUIDADOR_FIJO", estado="INACTIVA")
    with django_capture_on_commit_callbacks(execute=True):
        membresia = alta_membresia(admin, usuario_id=20, rol="CUIDADOR_FIJO")
        with pytest.raises(ConflictoMembresia):
            desactivar_membresia(admin, propia.pk)
        with pytest.raises(ReautenticacionRequerida):
            desactivar_membresia(actor(step_up=False), membresia.pk)
        reactivar_membresia(admin, inactiva.pk)
    assert (AvisoPendiente.objects.count(), rabbitmq.de_revocacion()) == (0, [])


def test_sin_rabbitmq_la_baja_se_mantiene_y_el_aviso_espera(
    admin, padre, rabbitmq, caplog, django_capture_on_commit_callbacks
):
    rabbitmq.caido = True
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, padre.pk)
    padre.refresh_from_db()
    assert padre.estado == "INACTIVA"
    # Se detiene en el primer fallo: el segundo no se intentó.
    assert list(AvisoPendiente.objects.order_by("pk").values_list("cola", "intentos")) == [
        ("auth.revocaciones", 1),
        ("retiros.revocaciones", 0),
    ]
    assert "Aviso pendiente sin enviar" in caplog.text
    # El log no lleva el evento.
    assert "usuario_id" not in caplog.text



@pytest.mark.parametrize("operacion", ["update", "delete"])
def test_un_fallo_de_la_base_tras_la_baja_no_la_tumba(
    admin, padre, rabbitmq, monkeypatch, caplog, django_capture_on_commit_callbacks, operacion
):
    """La baja ya está confirmada: si la base falla al anotar el intento o al borrar, solo queda en el log."""
    if operacion == "update":
        rabbitmq.caido = True
    original = getattr(avisos.AvisoPendiente.objects.none().__class__, operacion)

    def falla(self, *args, **kwargs):
        if self.model is AvisoPendiente:
            raise OperationalError("sin base")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(avisos.AvisoPendiente.objects.none().__class__, operacion, falla)
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, padre.pk)
    padre.refresh_from_db()
    assert padre.estado == "INACTIVA"
    assert AvisoPendiente.objects.count() == 2
    assert "los reintentará el worker" in caplog.text
    assert "usuario_id" not in caplog.text


def test_el_reintento_envia_el_mismo_evento(admin, padre, rabbitmq, django_capture_on_commit_callbacks):
    rabbitmq.caido = True
    with django_capture_on_commit_callbacks(execute=True):
        desactivar_membresia(admin, padre.pk)
    guardado = _pendientes()[0][1]
    rabbitmq.caido = False
    assert avisos.enviar() == 2
    assert rabbitmq.de_revocacion() == [(cola, guardado) for cola in COLAS]
    assert AvisoPendiente.objects.count() == 0


def test_enviar_respeta_el_orden_y_el_lote(admin, rabbitmq):
    for numero in range(5):
        AvisoPendiente.objects.create(cola=COLAS[numero % 2], cuerpo=json.dumps({"n": numero}))
    assert avisos.enviar(lote=3) == 3
    assert [evento["n"] for _, evento in rabbitmq.enviados] == [0, 1, 2]
    assert AvisoPendiente.objects.count() == 2


def test_un_aviso_con_otra_cola_no_se_guarda(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        AvisoPendiente.objects.create(cola="audit.events", cuerpo="{}")


@pytest.fixture
def sin_cerrar_conexiones(monkeypatch):
    """El comando cierra conexiones viejas en cada ronda; aquí cerraría la de la transacción de la prueba."""
    monkeypatch.setattr(enviar_avisos, "close_old_connections", lambda: None)


def test_el_comando_envia_todo_lo_pendiente_y_termina(admin, rabbitmq, monkeypatch, sin_cerrar_conexiones):
    monkeypatch.setattr(avisos, "LOTE", 2)
    for numero in range(5):
        AvisoPendiente.objects.create(cola=COLAS[0], cuerpo=json.dumps({"n": numero}))
    call_command("enviar_avisos", "--una-vez")
    assert [evento["n"] for _, evento in rabbitmq.enviados] == [0, 1, 2, 3, 4]
    assert AvisoPendiente.objects.count() == 0


def test_el_comando_sin_rabbitmq_no_se_cae(admin, rabbitmq, sin_cerrar_conexiones):
    AvisoPendiente.objects.create(cola=COLAS[0], cuerpo="{}")
    rabbitmq.caido = True
    call_command("enviar_avisos", "--una-vez")
    assert AvisoPendiente.objects.get().intentos == 1


def test_el_comando_sin_base_no_se_cae(monkeypatch, caplog, sin_cerrar_conexiones):
    def sin_base(*args, **kwargs):
        raise OperationalError("sin conexión")

    monkeypatch.setattr(avisos, "enviar", sin_base)
    with caplog.at_level(logging.ERROR):
        call_command("enviar_avisos", "--una-vez")
    assert "Avisos en espera" in caplog.text


def test_la_baja_por_http_envia_el_aviso(admin, padre, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        respuesta = cliente().post(f"/api/v1/identidades/membresias/{padre.pk}/desactivar/")
    assert respuesta.status_code == 200
    assert [cola for cola, _ in rabbitmq.de_revocacion()] == COLAS


def test_la_baja_por_http_responde_200_aunque_la_base_falle_al_enviar(
    admin, padre, rabbitmq, monkeypatch, django_capture_on_commit_callbacks
):
    def falla(ids=None, **kwargs):
        raise OperationalError("sin base")

    monkeypatch.setattr(avisos, "enviar", falla)
    with django_capture_on_commit_callbacks(execute=True):
        respuesta = cliente().post(f"/api/v1/identidades/membresias/{padre.pk}/desactivar/")
    assert respuesta.status_code == 200
    assert AvisoPendiente.objects.count() == 2
