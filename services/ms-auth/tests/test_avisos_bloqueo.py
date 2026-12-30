"""`cuenta.bloqueada` queda guardado si RabbitMQ no lo recibe (#21).

El bloqueo se confirma igual. `enviar_avisos` reintenta el mismo evento hasta que salga.
"""
import json
import logging
from datetime import datetime

import pytest
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, transaction

from cuentas import avisos, services
from cuentas.management.commands import enviar_avisos
from cuentas.models import AvisoPendiente, Usuario
from shared import event_bus
from tests.conftest import CLAVE, CORREO
from tests.test_administracion import administrador, estado  # noqa: F401
from tests.test_sesiones import abrir, rechazo, vive  # noqa: F401

pytestmark = pytest.mark.django_db


def _caido(*args, **kwargs):
    raise OSError("sin conexión")


def _cuerpo():
    return json.loads(AvisoPendiente.objects.get().cuerpo)


def test_el_aviso_esta_guardado_antes_de_publicarlo(abrir, monkeypatch):
    usuario, _, _ = abrir()
    visto = {}

    def publicar(cola, evento):
        visto["en_tabla"] = AvisoPendiente.objects.count()
        visto["cola"] = cola
        visto["evento"] = evento

    monkeypatch.setattr(event_bus, "publicar", publicar)
    services.bloquear_cuenta(usuario.pk, actor_id=1)
    assert visto["en_tabla"] == 1
    assert visto["cola"] == event_bus.COLA_REVOCACIONES_RETIROS
    assert AvisoPendiente.objects.count() == 0
    assert visto["evento"]["event_id"]
    assert visto["evento"]["version"] == event_bus.VERSION_EVENTO


def test_el_aviso_solo_lleva_ids(abrir, monkeypatch):
    usuario, _, _ = abrir()
    publicado = {}

    def publicar(cola, evento):
        publicado.update(evento)

    monkeypatch.setattr(event_bus, "publicar", publicar)
    services.bloquear_cuenta(usuario.pk, actor_id=7)
    assert publicado == {
        "event_id": publicado["event_id"],
        "version": event_bus.VERSION_EVENTO,
        "tipo": "cuenta.bloqueada",
        "ocurrido_en": publicado["ocurrido_en"],
        "institucion_id": None,
        "actor_id": 7,
        "usuario_id": usuario.pk,
    }
    assert datetime.fromisoformat(publicado["ocurrido_en"]).tzinfo is not None
    assert type(publicado["actor_id"]) is int and type(publicado["usuario_id"]) is int
    assert CORREO not in json.dumps(publicado) and usuario.correo not in json.dumps(publicado)


def test_sin_rabbitmq_el_bloqueo_se_queda_y_el_aviso_espera(abrir, enviar, monkeypatch, caplog):
    usuario, _, tokens = abrir()

    def caido(*args, **kwargs):
        raise OSError("sin conexión")

    with caplog.at_level(logging.WARNING):
        monkeypatch.setattr(event_bus, "publicar", caido)
        services.bloquear_cuenta(usuario.pk, actor_id=1)
    usuario.refresh_from_db()
    assert usuario.estado_cuenta == Usuario.Estado.BLOQUEADA
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == "TOKEN_INVALIDO"
    assert not vive(tokens["access"]) and not vive(tokens["refresh"])
    aviso = AvisoPendiente.objects.get()
    assert (aviso.cola, aviso.intentos) == (event_bus.COLA_REVOCACIONES_RETIROS, 1)
    assert "Aviso pendiente sin enviar" in caplog.text
    assert usuario.correo not in caplog.text and CORREO not in caplog.text


def test_el_reintento_envia_el_mismo_evento(abrir, monkeypatch):
    usuario, _, _ = abrir()

    def caido(*args, **kwargs):
        raise ConnectionError("sin conexión")

    monkeypatch.setattr(event_bus, "publicar", caido)
    services.bloquear_cuenta(usuario.pk, actor_id=1)
    guardado = _cuerpo()
    enviados = []
    monkeypatch.setattr(event_bus, "publicar", lambda cola, evento: enviados.append((cola, evento)))
    assert avisos.enviar() == 1
    assert enviados == [(event_bus.COLA_REVOCACIONES_RETIROS, guardado)]
    assert AvisoPendiente.objects.count() == 0


def test_repetir_el_bloqueo_no_pierde_el_aviso_que_esperaba(abrir, monkeypatch):
    usuario, _, _ = abrir()
    monkeypatch.setattr(event_bus, "publicar", _caido)
    services.bloquear_cuenta(usuario.pk, actor_id=1)
    primero = _cuerpo()["event_id"]
    services.bloquear_cuenta(usuario.pk, actor_id=1)
    assert AvisoPendiente.objects.count() == 2
    enviados = []
    monkeypatch.setattr(event_bus, "publicar", lambda cola, evento: enviados.append(evento))
    assert avisos.enviar() == 2
    assert [evento["event_id"] for evento in enviados][0] == primero
    assert {evento["usuario_id"] for evento in enviados} == {usuario.pk}


def test_un_fallo_de_la_base_al_enviar_no_deshace_el_bloqueo(abrir, monkeypatch, caplog):
    usuario, _, _ = abrir()

    def falla(ids=None, **kwargs):
        raise OperationalError("sin base")

    monkeypatch.setattr(avisos, "enviar", falla)
    with caplog.at_level(logging.WARNING):
        services.bloquear_cuenta(usuario.pk, actor_id=1)
    assert estado(usuario) == "BLOQUEADA"
    assert AvisoPendiente.objects.count() == 1
    assert "los reintentará el worker" in caplog.text
    assert usuario.correo not in caplog.text


def test_bloquear_por_http_responde_200_aunque_rabbit_falle(administrador, abrir, enviar, monkeypatch):
    _, _, delicado = administrador()
    victima, _, _ = abrir()

    def caido(*args, **kwargs):
        raise OSError("sin conexión")

    monkeypatch.setattr(event_bus, "publicar", caido)
    respuesta = enviar(f"cuentas/{victima.pk}/bloquear", access=delicado)
    assert respuesta.status_code == 200 and respuesta.json()["datos"] == {}
    texto = respuesta.content.decode()
    assert estado(victima) == "BLOQUEADA"
    for secreto in (CLAVE, victima.password_hash, victima.totp_secreto_cifrado):
        assert not secreto or secreto not in texto
    assert AvisoPendiente.objects.count() == 1
    assert victima.correo not in AvisoPendiente.objects.get().cuerpo


def test_una_cola_distinta_no_se_guarda(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        AvisoPendiente.objects.create(cola="audit.events", cuerpo="{}")


@pytest.fixture
def sin_cerrar_conexiones(monkeypatch):
    """El comando cierra conexiones viejas en cada ronda; aquí cerraría la de la transacción de la prueba."""
    monkeypatch.setattr(enviar_avisos, "close_old_connections", lambda: None)


def test_el_comando_envia_lo_pendiente_y_termina(abrir, monkeypatch, sin_cerrar_conexiones):
    usuario, _, _ = abrir()
    monkeypatch.setattr(event_bus, "publicar", _caido)
    services.bloquear_cuenta(usuario.pk, actor_id=1)
    enviados = []
    monkeypatch.setattr(event_bus, "publicar", lambda cola, evento: enviados.append(evento))
    call_command("enviar_avisos", "--una-vez")
    assert enviados[0]["usuario_id"] == usuario.pk
    assert AvisoPendiente.objects.count() == 0


def test_el_comando_sin_rabbitmq_no_se_cae(db, monkeypatch, sin_cerrar_conexiones):
    AvisoPendiente.objects.create(cola=avisos.COLA, cuerpo="{}")

    def caido(*args, **kwargs):
        raise ConnectionError("sin conexión")

    monkeypatch.setattr(event_bus, "publicar", caido)
    call_command("enviar_avisos", "--una-vez")
    assert AvisoPendiente.objects.get().intentos == 1


def test_el_comando_sin_base_no_se_cae(monkeypatch, caplog, sin_cerrar_conexiones):
    def sin_base(*args, **kwargs):
        raise OperationalError("sin conexión")

    monkeypatch.setattr(avisos, "enviar", sin_base)
    with caplog.at_level(logging.ERROR):
        call_command("enviar_avisos", "--una-vez")
    assert "Avisos en espera" in caplog.text
