"""Contrato de eventos de RabbitMQ (BE-4.4): event_id/version en todo evento
publicado, reintentos con dead-letter queue al fallar el consumidor, y el catálogo
mínimo de tipos de evento. Todo con un canal/conexión falsos: estas pruebas no
necesitan RabbitMQ real."""
import json

import pytest

from shared.event_bus import (
    CATALOGO_EVENTOS_MINIMO,
    COLA_ALERTAS,
    COLA_AUDITORIA,
    COLA_NOTIFICACIONES,
    COLA_REVOCACIONES_AUTH,
    COLA_REVOCACIONES_RETIROS,
    consumir,
    publicar,
)


class _CanalFalso:
    def __init__(self):
        self.colas_declaradas = []
        self.publicados = []  # (routing_key, body_dict_o_None_si_no_es_JSON)
        self.publicados_crudo = []  # (routing_key, body_bytes_tal_cual)

    def queue_declare(self, queue, durable=True):
        self.colas_declaradas.append(queue)

    def basic_publish(self, exchange, routing_key, body, properties=None):
        self.publicados_crudo.append((routing_key, body))
        try:
            cuerpo = json.loads(body)
        except (ValueError, TypeError, RecursionError):
            cuerpo = None
        self.publicados.append((routing_key, cuerpo))

    def basic_qos(self, prefetch_count):
        pass

    def basic_consume(self, queue, on_message_callback):
        self._callback = on_message_callback

    def start_consuming(self):
        pass

    def basic_ack(self, delivery_tag):
        pass


class _ConexionFalsa:
    def __init__(self, canal):
        self._canal = canal

    def channel(self):
        return self._canal

    def close(self):
        pass


@pytest.fixture
def canal_falso(monkeypatch):
    import shared.event_bus as event_bus

    canal = _CanalFalso()
    monkeypatch.setattr(event_bus, "_conexion", lambda: _ConexionFalsa(canal))
    return canal


def test_publicar_agrega_event_id_y_version_si_el_dict_no_los_trae(canal_falso):
    evento_devuelto = publicar(COLA_AUDITORIA, {"tipo": "retiro.confirmado"})

    assert "event_id" in evento_devuelto
    assert evento_devuelto["version"] == "1.0"
    _, publicado = canal_falso.publicados[0]
    assert publicado["event_id"] == evento_devuelto["event_id"]


def test_publicar_respeta_el_event_id_si_el_llamador_ya_lo_puso(canal_falso):
    evento_devuelto = publicar(COLA_AUDITORIA, {"event_id": "mio-123", "tipo": "x"})

    assert evento_devuelto["event_id"] == "mio-123"
    _, publicado = canal_falso.publicados[0]
    assert publicado["event_id"] == "mio-123"


def test_un_broker_bloqueado_no_espera_para_siempre(settings):
    from shared import event_bus

    settings.RABBITMQ_URL = "amqp://invitado:invitado@127.0.0.1:5672/"
    parametros = event_bus._parametros()
    assert parametros.blocked_connection_timeout == event_bus.ESPERA_BROKER_BLOQUEADO_SEGUNDOS


def test_la_url_puede_fijar_la_espera_del_broker_bloqueado(settings):
    from shared import event_bus

    settings.RABBITMQ_URL = "amqp://invitado:invitado@127.0.0.1:5672/?blocked_connection_timeout=2"
    parametros = event_bus._parametros()
    assert parametros.blocked_connection_timeout == 2


def test_colas_del_contrato_tienen_los_nombres_acordados():
    assert COLA_AUDITORIA == "audit.events"
    assert COLA_NOTIFICACIONES == "notificaciones.eventos"
    assert COLA_ALERTAS == "alertas.actividad_sospechosa"
    assert COLA_REVOCACIONES_RETIROS == "retiros.revocaciones"
    assert COLA_REVOCACIONES_AUTH == "auth.revocaciones"


def test_catalogo_minimo_incluye_los_tipos_acordados():
    esperados = {
        "auth.login",
        "auth.bloqueo",
        "auth.totp_invalido",
        "auth.recuperacion",
        "institucion.estado",
        "autorizacion.revocada",
        "cuenta.bloqueada",
        "membresia.desactivada",
        "retiro.confirmado",
        "pase.emitido",
        "qr.firma_invalida",
    }
    assert esperados <= CATALOGO_EVENTOS_MINIMO


def test_consumir_reintenta_y_luego_manda_a_la_dlq_si_siempre_falla(canal_falso):
    def _callback_que_siempre_falla(evento):
        raise ValueError("boom")

    consumir("cola.de.prueba", _callback_que_siempre_falla, max_reintentos=2)

    evento_inicial = {"event_id": "abc", "tipo": "x"}
    body = json.dumps(evento_inicial).encode()

    # Simula las entregas sucesivas del mismo mensaje (RabbitMQ redelivera lo que
    # se republica en la misma cola).
    for _ in range(3):
        canal_falso._callback(canal_falso, _Metodo(), None, body)
        if canal_falso.publicados:
            routing_key, cuerpo = canal_falso.publicados[-1]
            body = json.dumps(cuerpo).encode()

    rutas = [r for r, _ in canal_falso.publicados]
    assert rutas[-1] == "cola.de.prueba.dlq"
    assert canal_falso.publicados[-1][1]["_reintentos"] == 3
    assert "cola.de.prueba.dlq" in canal_falso.colas_declaradas


def test_consumir_no_reintenta_si_el_callback_no_falla(canal_falso):
    recibidos = []
    consumir("cola.ok", recibidos.append)

    canal_falso._callback(canal_falso, _Metodo(), None, json.dumps({"tipo": "x"}).encode())

    assert len(recibidos) == 1
    assert canal_falso.publicados == []  # nunca reintentó ni mandó a la DLQ


def test_mensaje_que_no_es_json_va_directo_a_la_dlq_sin_reintentos(canal_falso):
    """#41: json.loads(body) estaba fuera del try/except; un mensaje que no es
    JSON valido tumbaba el consumidor en vez de ir a la DLQ."""
    llamadas = []
    consumir("cola.de.prueba", llamadas.append, max_reintentos=2)

    body_invalido = b"esto no es json {"
    canal_falso._callback(canal_falso, _Metodo(), None, body_invalido)

    assert llamadas == []  # el callback nunca se llamó con un evento malo
    rutas = [r for r, _ in canal_falso.publicados_crudo]
    assert rutas == ["cola.de.prueba.dlq"]
    # va con su contenido original, sin el contador de reintentos que sí se le
    # agrega a un evento que sí pudo parsearse.
    _, cuerpo_enviado = canal_falso.publicados_crudo[0]
    assert cuerpo_enviado == body_invalido


def test_mensaje_que_es_una_lista_va_directo_a_la_dlq_sin_reintentos(canal_falso):
    """#41: un mensaje que sí es JSON válido pero no es un objeto (p. ej. una
    lista) también debía ir directo a la DLQ, no tumbar el consumidor."""
    llamadas = []
    consumir("cola.de.prueba", llamadas.append, max_reintentos=2)

    body_lista = json.dumps([1, 2, 3]).encode()
    canal_falso._callback(canal_falso, _Metodo(), None, body_lista)

    assert llamadas == []
    rutas = [r for r, _ in canal_falso.publicados_crudo]
    assert rutas == ["cola.de.prueba.dlq"]
    _, cuerpo_enviado = canal_falso.publicados_crudo[0]
    assert cuerpo_enviado == body_lista


def test_json_demasiado_anidado_va_directo_a_la_dlq_sin_tumbar_el_consumidor(canal_falso):
    """#84: json.loads agotaba la pila con RecursionError en un JSON con miles de
    niveles anidados; no caía en (ValueError, TypeError) y tumbaba el consumidor."""
    llamadas = []
    consumir("cola.de.prueba", llamadas.append, max_reintentos=2)

    body_anidado = b"[" * 100_000 + b"]" * 100_000
    canal_falso._callback(canal_falso, _Metodo(), None, body_anidado)

    assert llamadas == []
    rutas = [r for r, _ in canal_falso.publicados_crudo]
    assert rutas == ["cola.de.prueba.dlq"]
    _, cuerpo_enviado = canal_falso.publicados_crudo[0]
    assert cuerpo_enviado == body_anidado


@pytest.mark.parametrize("reintentos_invalido", ["mucho", -1, 999, True, 1.5])
def test_reintentos_invalido_va_directo_a_la_dlq_sin_reintentar(canal_falso, reintentos_invalido):
    """#84: `_reintentos` que no fuera un entero (p. ej. un texto) tumbaba el
    consumidor en el `+ 1`; uno negativo o ya mayor a max_reintentos dejaba el
    mensaje reintentandose casi sin fin."""

    def _callback_que_siempre_falla(evento):
        raise ValueError("boom")

    consumir("cola.de.prueba", _callback_que_siempre_falla, max_reintentos=2)

    evento = {"event_id": "abc", "tipo": "x", "_reintentos": reintentos_invalido}
    canal_falso._callback(canal_falso, _Metodo(), None, json.dumps(evento).encode())

    rutas = [r for r, _ in canal_falso.publicados]
    assert rutas == ["cola.de.prueba.dlq"]
    # se manda tal cual llegó, sin incrementar un contador en el que no se confía.
    assert canal_falso.publicados[0][1]["_reintentos"] == reintentos_invalido


class _Metodo:
    delivery_tag = 1
