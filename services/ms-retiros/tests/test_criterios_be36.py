"""Criterios de aceptación de BE-3.6 (#36): publicar retiro.confirmado y pase.emitido."""
import json
import logging
import threading
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import OperationalError, transaction
from django.utils import timezone

from retiros import publicacion
from retiros.publicacion import _en_segundo_plano as enviar_en_segundo_plano
from retiros.almacen import AlmacenEnMemoria, usar
from retiros.models import AvisoPendiente, EvidenciaHuerfana, PaseQR, Retiro
from shared.event_bus import CATALOGO_EVENTOS_MINIMO
from tests.conftest import (
    CUENTA,
    DEL_FIJO,
    DEL_PADRE,
    DEL_PADRE_HERMANO,
    ESTUDIANTE,
    FIJO,
    GUARDIA,
    HERMANO,
    OTRO_PADRE,
    abrir,
    cliente,
    estatico,
    local,
    rotar,
    validar,
)
from tests.test_criterios_be35 import _consumido, _ficha_hermano, confirmar

pytestmark = pytest.mark.django_db

COLAS = ["audit.events", "notificaciones.eventos"]


@pytest.fixture(autouse=True)
def memoria():
    caja = AlmacenEnMemoria()
    usar(caja)
    yield caja
    usar(None)


@pytest.fixture(autouse=True)
def rabbitmq(monkeypatch):
    """Doble de RabbitMQ: guarda lo publicado y puede simular una caída."""

    class Doble:
        caido = False
        enviados: list = []

        def publicar(self, cola, evento):
            if self.caido:
                raise ConnectionError("sin conexión")
            self.enviados.append((cola, json.loads(json.dumps(evento))))
            return evento

    doble = Doble()
    doble.enviados = []
    monkeypatch.setattr(publicacion.event_bus, "publicar", doble.publicar)
    # En producción el envío va a otro hilo. Aquí la base es SQLite en memoria: otro hilo no la ve.
    monkeypatch.setattr(publicacion, "_en_segundo_plano", lambda objetivo: objetivo())
    return doble


def _de(rabbitmq, tipo):
    return [evento for _cola, evento in rabbitmq.enviados if evento["tipo"] == tipo]


def test_abrir_publica_pase_emitido_una_vez_y_rotar_no(reloj, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        respuesta = abrir()
        assert rotar(respuesta.json()["sesion_id"]).status_code == 200
    assert respuesta.status_code == 201
    assert [cola for cola, _ in rabbitmq.enviados] == COLAS
    auditoria, aviso = (evento for _cola, evento in rabbitmq.enviados)
    assert auditoria["event_id"] == aviso["event_id"]
    assert auditoria["tipo"] == aviso["tipo"] == "pase.emitido"
    assert auditoria["tipo"] in CATALOGO_EVENTOS_MINIMO
    assert auditoria["categoria"] == "OPERATIVA" and auditoria["resultado"] == "EXITO"
    assert auditoria["actor_id"] == CUENTA
    assert auditoria["detalle"]["tipo_pase"] == "DINAMICO"
    assert auditoria["detalle"]["estudiante_ids"] == [ESTUDIANTE]
    assert auditoria["detalle"]["emisor_id"] == CUENTA
    assert aviso["destinatario_ids"] == [CUENTA]
    assert aviso["titulo"] == aviso["mensaje"] == "Pase emitido"
    assert aviso["detalle"] == auditoria["detalle"]
    texto = json.dumps(rabbitmq.enviados)
    assert respuesta.json()["token"] not in texto
    assert "Luis" not in texto and "Paz" not in texto
    assert "foto" not in texto and "hash_token" not in texto
    assert not AvisoPendiente.objects.exists()


def test_el_estatico_avisa_al_crearlo_y_no_al_mostrarlo(reloj, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        primero = estatico()
        assert estatico().status_code == 200
    assert primero.status_code == 201
    assert [evento["tipo"] for _cola, evento in rabbitmq.enviados] == ["pase.emitido", "pase.emitido"]
    assert rabbitmq.enviados[0][1]["detalle"]["tipo_pase"] == "ESTATICO"
    assert rabbitmq.enviados[0][1]["detalle"]["sesion_id"] is None
    assert primero.json()["token"] not in json.dumps(rabbitmq.enviados)


def test_confirmar_publica_una_vez_aunque_se_repita(reloj, red, rabbitmq, django_capture_on_commit_callbacks):
    _ficha_hermano(red)
    guardia = cliente("GUARDIA", GUARDIA, sub="900")
    with django_capture_on_commit_callbacks(execute=True):
        token = _consumido(reloj, DEL_PADRE, DEL_PADRE_HERMANO)
        assert confirmar(token, (ESTUDIANTE, HERMANO), quien=guardia).status_code == 201
        assert confirmar(token, (ESTUDIANTE, HERMANO), quien=guardia).status_code == 200
    retiros = [evento for evento in _de(rabbitmq, "retiro.confirmado") if evento.get("categoria") == "OPERATIVA"]
    avisos = [evento for evento in _de(rabbitmq, "retiro.confirmado") if "destinatario_ids" in evento]
    assert len(retiros) == len(avisos) == 1
    assert retiros[0]["event_id"] == avisos[0]["event_id"]
    assert retiros[0]["actor_id"] == 900
    assert avisos[0]["destinatario_ids"] == [CUENTA]
    assert avisos[0]["mensaje"] == "Retiro registrado"
    assert retiros[0]["detalle"]["estudiante_ids"] == [ESTUDIANTE, HERMANO]
    assert len(retiros[0]["detalle"]["retiro_ids"]) == 2
    assert "puerta_id" in retiros[0]["detalle"] and "guardia_perfil_id" in retiros[0]["detalle"]
    texto = json.dumps(_de(rabbitmq, "retiro.confirmado"))
    assert token not in texto
    assert "Luis" not in texto and "Lua" not in texto and "Paz" not in texto
    assert "foto" not in texto
    # Abrir el grupal también avisó, una sola vez.
    assert len(_de(rabbitmq, "pase.emitido")) == 2


def test_la_entrega_parcial_avisa_por_cada_pase(reloj, red, rabbitmq, django_capture_on_commit_callbacks):
    _ficha_hermano(red)
    with django_capture_on_commit_callbacks(execute=True):
        token = _consumido(reloj, DEL_PADRE, DEL_PADRE_HERMANO)
        assert confirmar(token, (ESTUDIANTE,)).status_code == 201
        otro = _consumido(reloj, DEL_PADRE_HERMANO)
        assert confirmar(otro, (HERMANO,)).status_code == 201
    auditorias = [evento for evento in _de(rabbitmq, "retiro.confirmado") if evento.get("categoria") == "OPERATIVA"]
    assert [evento["detalle"]["estudiante_ids"] for evento in auditorias] == [[ESTUDIANTE], [HERMANO]]


def test_confirmar_sin_consumir_no_avisa_el_retiro(reloj, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        reloj(local("12:50"))
        token = abrir().json()["token"]
        assert confirmar(token).status_code == 409
    assert _de(rabbitmq, "retiro.confirmado") == []
    assert len(_de(rabbitmq, "pase.emitido")) == 2


def test_si_la_transaccion_se_revierte_no_queda_aviso(reloj, rabbitmq, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            abrir()
            raise RuntimeError
    assert (AvisoPendiente.objects.count(), PaseQR.objects.count(), rabbitmq.enviados) == (0, 0, [])


def test_sin_rabbit_el_pase_queda_y_el_reintento_repite_el_evento(
    reloj, rabbitmq, caplog, django_capture_on_commit_callbacks, monkeypatch
):
    # El comando cierra conexiones viejas; en SQLite en memoria eso vacía la base de la prueba.
    from retiros.management.commands import enviar_avisos

    monkeypatch.setattr(enviar_avisos, "close_old_connections", lambda: None)
    rabbitmq.caido = True
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        token = abrir().json()["token"]
    assert PaseQR.objects.count() == 1
    assert token not in caplog.text
    assert list(AvisoPendiente.objects.order_by("pk").values_list("cola", "intentos")) == [
        ("audit.events", 1),
        ("notificaciones.eventos", 0),
    ]
    cuerpos = [aviso.cuerpo for aviso in AvisoPendiente.objects.order_by("pk")]
    rabbitmq.caido = False
    call_command("enviar_avisos", "--una-vez")
    assert not AvisoPendiente.objects.exists()
    assert [evento for _cola, evento in rabbitmq.enviados] == [json.loads(cuerpo) for cuerpo in cuerpos]
    assert rabbitmq.enviados[0][1]["event_id"] == rabbitmq.enviados[1][1]["event_id"]


def test_el_envio_tras_guardar_no_espera_a_rabbit(monkeypatch):
    vistos = {}

    class Hilo:
        def __init__(self, target, daemon):
            vistos["daemon"] = daemon
            vistos["target"] = target

        def start(self):
            vistos["arranco"] = True

        def join(self, timeout=None):
            vistos["espero"] = True

    monkeypatch.setattr(publicacion.threading, "Thread", Hilo)
    enviar_en_segundo_plano(lambda: vistos.setdefault("corrio", True))
    assert vistos["daemon"] is True and vistos["arranco"] is True
    assert "corrio" not in vistos


def test_dos_envios_no_publican_la_fila_que_ya_esta_arrendada(rabbitmq, monkeypatch):
    cuerpo = json.dumps({"event_id": "e-1", "version": "1.0", "tipo": "pase.emitido"})
    AvisoPendiente.objects.create(cola="audit.events", clave="pase.emitido:7", cuerpo=cuerpo)
    AvisoPendiente.objects.create(cola="notificaciones.eventos", clave="pase.emitido:7", cuerpo=cuerpo)
    veces = {"n": 0}

    def publicar(cola, evento):
        veces["n"] += 1
        if veces["n"] == 1:
            publicacion.enviar()
        rabbitmq.enviados.append((cola, json.loads(json.dumps(evento))))

    monkeypatch.setattr(publicacion.event_bus, "publicar", publicar)
    publicacion.enviar()
    assert len(rabbitmq.enviados) == 2
    assert {cola for cola, _ in rabbitmq.enviados} == set(COLAS)
    assert rabbitmq.enviados[0][1]["event_id"] == rabbitmq.enviados[1][1]["event_id"]
    assert not AvisoPendiente.objects.exists()


def test_un_cuerpo_ilegible_no_frena_y_se_aparta(rabbitmq, settings):
    settings.AVISOS_MAX_INTENTOS_CUERPO = 2
    malo = AvisoPendiente.objects.create(cola="audit.events", clave="pase.emitido:1", cuerpo="{")
    bueno = AvisoPendiente.objects.create(
        cola="notificaciones.eventos",
        clave="pase.emitido:1",
        cuerpo=json.dumps({"event_id": "e-2", "version": "1.0", "tipo": "pase.emitido"}),
    )
    assert publicacion.enviar() == 1
    malo.refresh_from_db()
    assert (malo.intentos, malo.detenido, malo.reclamado_en) == (1, False, None)
    assert not AvisoPendiente.objects.filter(pk=bueno.pk).exists()
    assert rabbitmq.enviados[0][1]["event_id"] == "e-2"
    publicacion.enviar()
    malo.refresh_from_db()
    assert malo.detenido is True and malo.intentos == 2
    assert publicacion.enviar() == 0
    malo.refresh_from_db()
    assert malo.intentos == 2


def test_un_arriendo_vencido_se_puede_volver_a_tomar(rabbitmq, settings):
    cuerpo = json.dumps({"event_id": "e-8", "version": "1.0", "tipo": "pase.emitido"})
    aviso = AvisoPendiente.objects.create(
        cola="audit.events",
        clave="pase.emitido:8",
        cuerpo=cuerpo,
        reclamado_en=timezone.now() - timedelta(seconds=settings.AVISOS_ARRENDAMIENTO_SEGUNDOS + 5),
    )
    assert publicacion.enviar() == 1
    assert not AvisoPendiente.objects.filter(pk=aviso.pk).exists()


def test_soltar_no_borra_el_arriendo_de_otro_intento():
    aviso = AvisoPendiente.objects.create(
        cola="audit.events", clave="pase.emitido:4", cuerpo="{}", reclamado_en=timezone.now()
    )
    aviso.refresh_from_db()
    publicacion._soltar(aviso.pk, aviso.reclamado_en - timedelta(seconds=30))
    aviso.refresh_from_db()
    assert aviso.reclamado_en is not None


def test_un_fallo_que_no_es_el_cuerpo_no_aparta_el_aviso(rabbitmq, monkeypatch, settings):
    settings.AVISOS_MAX_INTENTOS_CUERPO = 1

    def publicar(cola, evento):
        raise ValueError("broker")

    monkeypatch.setattr(publicacion.event_bus, "publicar", publicar)
    aviso = AvisoPendiente.objects.create(
        cola="audit.events",
        clave="pase.emitido:6",
        cuerpo=json.dumps({"event_id": "e-6", "version": "1.0", "tipo": "pase.emitido"}),
        intentos=50,
    )
    assert publicacion.enviar() == 0
    aviso.refresh_from_db()
    assert aviso.detenido is False and aviso.intentos == 51 and aviso.reclamado_en is None


def test_sin_cupo_el_hilo_no_arranca(monkeypatch):
    monkeypatch.setattr(publicacion, "_cupo", threading.BoundedSemaphore(0))
    vistos = {}
    enviar_en_segundo_plano(lambda: vistos.setdefault("corrio", True))
    assert "corrio" not in vistos


def test_un_fallo_de_red_no_aparta_el_aviso(rabbitmq, settings):
    settings.AVISOS_MAX_INTENTOS_CUERPO = 1
    aviso = AvisoPendiente.objects.create(
        cola="audit.events",
        clave="pase.emitido:9",
        cuerpo=json.dumps({"event_id": "e-9", "version": "1.0", "tipo": "pase.emitido"}),
        intentos=50,
    )
    rabbitmq.caido = True
    assert publicacion.enviar() == 0
    aviso.refresh_from_db()
    assert aviso.detenido is False and aviso.intentos == 51 and aviso.reclamado_en is None


def test_si_falla_la_base_al_enviar_el_pase_se_mantiene(reloj, monkeypatch, django_capture_on_commit_callbacks):
    def falla(*args, **kwargs):
        raise OperationalError("db")

    monkeypatch.setattr(publicacion, "enviar", falla)
    with django_capture_on_commit_callbacks(execute=True):
        assert abrir().status_code == 201
    assert PaseQR.objects.count() == 1
    assert AvisoPendiente.objects.count() == 2

def test_la_entrega_del_fijo_avisa_al_padre(
    reloj, rabbitmq, fijo_visible, django_capture_on_commit_callbacks
):
    fijo = cliente("CUIDADOR_FIJO", FIJO, sub="770")
    guardia = cliente("GUARDIA", GUARDIA, sub="900")
    with django_capture_on_commit_callbacks(execute=True):
        reloj(local("12:50"))
        abierto = abrir(fijo, DEL_FIJO)
        assert abierto.status_code == 201, abierto.json()
        token = abierto.json()["token"]
        assert validar(token).status_code == 200
        assert confirmar(token, quien=guardia).status_code == 201
    avisos = [evento for evento in _de(rabbitmq, "retiro.confirmado") if "destinatario_ids" in evento]
    auditorias = [evento for evento in _de(rabbitmq, "retiro.confirmado") if evento.get("categoria") == "OPERATIVA"]
    assert len(avisos) == len(auditorias) == 1
    assert avisos[0]["destinatario_ids"] == [CUENTA]
    assert avisos[0]["emisor_id"] is None
    assert avisos[0]["mensaje"] == "Retiro registrado"
    assert auditorias[0]["actor_id"] == 900
    assert auditorias[0]["detalle"]["emisor_id"] == 770
    pases = [evento for evento in _de(rabbitmq, "pase.emitido") if "destinatario_ids" in evento]
    assert [evento["destinatario_ids"] for evento in pases] == [[770]]
    texto = json.dumps(_de(rabbitmq, "retiro.confirmado"))
    assert token not in texto
    assert "Paz" not in texto and "1710034065" not in texto


def test_dos_padres_en_la_misma_entrega_no_se_registra(
    reloj, red, rabbitmq, caplog, django_capture_on_commit_callbacks
):
    _ficha_hermano(red)
    with caplog.at_level(logging.ERROR), django_capture_on_commit_callbacks(execute=True):
        token = _consumido(reloj, DEL_PADRE, DEL_PADRE_HERMANO)
        red.solicitantes[DEL_PADRE_HERMANO] = OTRO_PADRE
        assert confirmar(token, (ESTUDIANTE, HERMANO)).status_code == 503
    assert (Retiro.objects.count(), EvidenciaHuerfana.objects.count()) == (0, 0)
    assert _de(rabbitmq, "retiro.confirmado") == []
    assert "no tiene un solo padre" in caplog.text
    assert "Paz" not in caplog.text


def test_sin_padre_activo_la_entrega_queda_y_solo_se_audita(
    reloj, red, rabbitmq, caplog, django_capture_on_commit_callbacks
):
    with caplog.at_level(logging.WARNING), django_capture_on_commit_callbacks(execute=True):
        token = _consumido(reloj, DEL_PADRE)
        red.solicitantes[DEL_PADRE] = 999
        assert confirmar(token).status_code == 201
    assert Retiro.objects.count() == 1
    eventos = _de(rabbitmq, "retiro.confirmado")
    assert len(eventos) == 1
    assert eventos[0]["categoria"] == "OPERATIVA"
    assert "destinatario_ids" not in eventos[0]
    assert "Entrega sin aviso al padre" in caplog.text
    assert "Paz" not in caplog.text and "1710034065" not in caplog.text


def test_si_identidades_no_responde_la_cuenta_no_se_registra_la_entrega(
    reloj, red, rabbitmq, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        token = _consumido(reloj, DEL_PADRE)
        red.padre_caido = True
        assert confirmar(token).status_code == 503
    assert (Retiro.objects.count(), EvidenciaHuerfana.objects.count()) == (0, 0)
    assert _de(rabbitmq, "retiro.confirmado") == []
