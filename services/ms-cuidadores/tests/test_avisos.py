"""`autorizacion.revocada` en `retiros.revocaciones` con outbox (#116).

El aviso se guarda en la misma transacción que la revocación y sale al confirmarla. Si RabbitMQ falla,
la revocación se mantiene y `enviar_avisos` lo reintenta hasta que salga.
"""
import json
import logging

import pytest
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, transaction

from cuidadores import autorizaciones as a
from cuidadores import avisos
from cuidadores.management.commands import enviar_avisos
from cuidadores.models import AutorizacionCuidador, AvisoPendiente
from shared import event_bus
from tests.conftest import VINCULOS, cedula
from tests.test_api import URL, cliente, fila, redis_falso  # noqa: F401 - redis_falso se activa solo
from tests.test_autorizaciones import PADRE, guardada

pytestmark = pytest.mark.django_db

COLA = "retiros.revocaciones"


@pytest.fixture
def rabbitmq(monkeypatch):
    """Doble de RabbitMQ: guarda lo publicado y puede simular una caída."""

    class Doble:
        def __init__(self):
            self.caido = False
            self.falla_en = None
            self.intentos = 0
            self.enviados = []

        def publicar(self, cola, evento):
            self.intentos += 1
            # El tope evita que el comando gire sin fin si dejara de borrar lo publicado.
            if self.caido or self.intentos == self.falla_en or self.intentos > 50:
                raise ConnectionError("sin conexión")
            self.enviados.append((cola, evento))
            return evento

        def revocaciones(self):
            return [evento for cola, evento in self.enviados if cola == COLA]

    doble = Doble()
    monkeypatch.setattr(event_bus, "publicar", doble.publicar)
    return doble


def revocar(fila_):
    return a.revocar(PADRE, fila_.pk, vinculos=VINCULOS)


def _pendientes():
    return [(aviso.cola, json.loads(aviso.cuerpo)) for aviso in AvisoPendiente.objects.order_by("pk")]


def crear_aviso(numero):
    return AvisoPendiente.objects.create(cola=COLA, cuerpo=json.dumps({"n": numero}))


# --- Misma transacción que la revocación ---


def test_el_aviso_se_guarda_antes_de_confirmar_y_no_se_envia_todavia(rabbitmq, django_capture_on_commit_callbacks):
    vigente = fila()
    with django_capture_on_commit_callbacks():
        revocar(vigente)
        assert [cola for cola, _ in _pendientes()] == [COLA]
    assert rabbitmq.enviados == []


def test_si_la_transaccion_se_revierte_no_queda_aviso(rabbitmq, django_capture_on_commit_callbacks):
    vigente = fila()
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            revocar(vigente)
            raise RuntimeError
    assert (AvisoPendiente.objects.count(), rabbitmq.enviados) == (0, [])
    assert guardada(vigente).estado == "APROBADA"


def test_si_el_aviso_no_se_puede_guardar_la_revocacion_se_deshace(rabbitmq, monkeypatch):
    def sin_tabla(**datos):
        raise OperationalError("sin base")

    monkeypatch.setattr(AvisoPendiente.objects, "create", sin_tabla)
    vigente = fila()
    with pytest.raises(OperationalError):
        revocar(vigente)
    assert guardada(vigente).estado == "APROBADA"


def test_una_revocacion_rechazada_no_deja_aviso(rabbitmq, django_capture_on_commit_callbacks):
    pendiente = fila(estado="PENDIENTE")
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(a.ConflictoAutorizacion):
            revocar(pendiente)
    assert (AvisoPendiente.objects.count(), rabbitmq.enviados) == (0, [])


# --- Contenido ---


def test_el_aviso_lleva_el_formato_acordado_y_ningun_dato_personal(rabbitmq, django_capture_on_commit_callbacks):
    vigente = fila()
    with django_capture_on_commit_callbacks():
        revocar(vigente)
    cuerpo = AvisoPendiente.objects.get().cuerpo
    evento = json.loads(cuerpo)
    assert set(evento) == {
        "version", "event_id", "tipo", "ocurrido_en", "institucion_id", "actor_id", "autorizacion_id",
        "estudiante_id", "cuidador_id", "perfil_id", "revocada_en",
    }
    assert (evento["tipo"], evento["version"]) == ("autorizacion.revocada", event_bus.VERSION_EVENTO)
    assert (evento["autorizacion_id"], evento["estudiante_id"]) == (vigente.pk, vigente.estudiante_id)
    for campo in ("institucion_id", "actor_id", "autorizacion_id", "estudiante_id", "cuidador_id"):
        assert type(evento[campo]) is int, campo
    for dato in (cedula(1), "Rosa", "Mena", "@", "clave-secreta"):
        assert dato not in cuerpo, dato


# --- Envío inmediato y reintento ---


def test_al_confirmar_sale_enseguida_y_se_borra(rabbitmq, django_capture_on_commit_callbacks):
    vigente = fila()
    with django_capture_on_commit_callbacks(execute=True):
        revocar(vigente)
    assert [e["autorizacion_id"] for e in rabbitmq.revocaciones()] == [vigente.pk]
    assert AvisoPendiente.objects.count() == 0


def test_sin_rabbitmq_responde_200_y_el_worker_publica_despues_el_mismo_evento(
    rabbitmq, caplog, monkeypatch, django_capture_on_commit_callbacks
):
    monkeypatch.setattr(enviar_avisos, "close_old_connections", lambda: None)
    rabbitmq.caido = True
    vigente = fila()
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        assert cliente().post(f"{URL}{vigente.pk}/revocar/").status_code == 200
    assert AutorizacionCuidador.objects.get(pk=vigente.pk).estado == "REVOCADO"
    aviso = AvisoPendiente.objects.get()
    assert (aviso.cola, aviso.intentos) == (COLA, 1)
    assert "Aviso pendiente sin enviar" in caplog.text
    # El log no lleva el evento.
    assert "estudiante_id" not in caplog.text

    rabbitmq.caido = False
    call_command("enviar_avisos", "--una-vez")
    assert rabbitmq.revocaciones() == [json.loads(aviso.cuerpo)]
    assert rabbitmq.revocaciones()[0]["event_id"] == json.loads(aviso.cuerpo)["event_id"]
    assert AvisoPendiente.objects.count() == 0


@pytest.mark.parametrize("operacion", ["update", "delete"])
def test_un_fallo_de_la_base_tras_revocar_no_da_500(
    rabbitmq, monkeypatch, caplog, django_capture_on_commit_callbacks, operacion
):
    """La revocación ya está confirmada: si la base falla al anotar el intento o al borrar, solo queda en el log."""
    if operacion == "update":
        rabbitmq.caido = True
    clase = type(AvisoPendiente.objects.none())
    original = getattr(clase, operacion)

    def falla(self, *args, **kwargs):
        if self.model is AvisoPendiente:
            raise OperationalError("sin base")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(clase, operacion, falla)
    vigente = fila()
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        respuesta = cliente().post(f"{URL}{vigente.pk}/revocar/")
    assert respuesta.status_code == 200
    assert AvisoPendiente.objects.count() == 1
    assert "lo reintentará el worker" in caplog.text


# --- enviar() y el comando ---


def test_enviar_respeta_el_orden_y_el_lote(rabbitmq):
    for numero in range(5):
        crear_aviso(numero)
    assert avisos.enviar(lote=3) == 3
    assert [e["n"] for e in rabbitmq.revocaciones()] == [0, 1, 2]
    assert [json.loads(x.cuerpo)["n"] for x in AvisoPendiente.objects.order_by("pk")] == [3, 4]


def test_se_detiene_en_el_primer_fallo(rabbitmq):
    for numero in range(4):
        crear_aviso(numero)
    rabbitmq.falla_en = 2
    assert avisos.enviar() == 1
    assert rabbitmq.intentos == 2
    assert [(json.loads(x.cuerpo)["n"], x.intentos) for x in AvisoPendiente.objects.order_by("pk")] == [
        (1, 1), (2, 0), (3, 0),
    ]


def test_con_ids_solo_envia_esos(rabbitmq):
    _, segundo = crear_aviso(0), crear_aviso(1)
    assert avisos.enviar([segundo.pk]) == 1
    assert [e["n"] for e in rabbitmq.revocaciones()] == [1]
    assert AvisoPendiente.objects.count() == 1


def test_un_aviso_con_otra_cola_no_se_guarda():
    with pytest.raises(IntegrityError), transaction.atomic():
        AvisoPendiente.objects.create(cola="audit.events", cuerpo="{}")


@pytest.fixture
def sin_cerrar_conexiones(monkeypatch):
    """El comando cierra conexiones viejas en cada ronda; aquí cerraría la de la transacción de la prueba."""
    monkeypatch.setattr(enviar_avisos, "close_old_connections", lambda: None)


def test_el_comando_envia_todo_lo_pendiente_en_varios_lotes(rabbitmq, monkeypatch, sin_cerrar_conexiones):
    monkeypatch.setattr(avisos, "LOTE", 2)
    monkeypatch.setattr(avisos.enviar, "__kwdefaults__", {"lote": 2})
    for numero in range(5):
        crear_aviso(numero)
    call_command("enviar_avisos", "--una-vez")
    assert [e["n"] for e in rabbitmq.revocaciones()] == [0, 1, 2, 3, 4]
    assert AvisoPendiente.objects.count() == 0


def test_el_comando_sin_rabbitmq_no_se_cae(rabbitmq, sin_cerrar_conexiones):
    crear_aviso(0)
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
