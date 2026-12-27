"""BE-4.7: duplicados, reintentos y payloads sanitizados en el consumidor de audit.events."""
import pytest

from core.management.commands.consumir_auditoria import _registrar
from core.models import EventoAuditoria
from shared.event_bus import consumir

pytestmark = pytest.mark.django_db


def test_un_evento_repetido_con_el_mismo_event_id_no_se_audita_dos_veces():
    """Si RabbitMQ reentrega el mismo mensaje (reconexión, reintento), no debe
    quedar auditado dos veces: inflaria la bitacora y podria disparar una alerta
    de actividad sospechosa falsa por un FALLO duplicado."""
    mensaje = {
        "institucion_id": 1,
        "event_id": "11111111-1111-1111-1111-111111111111",
        "tipo": "auth.login",
        "actor_id": 10,
        "categoria": "TECNICA",
        "resultado": "EXITO",
    }
    _registrar(mensaje)
    _registrar(mensaje)  # reentrega

    assert EventoAuditoria.objects.filter(institucion_id=1).count() == 1


def test_eventos_distintos_sin_event_id_se_auditan_normalmente():
    """Sin event_id (mensaje antiguo, o publicado sin el helper versionado) no hay
    forma de detectar duplicados -- se sigue auditando, como antes de BE-4.7."""
    base = {"institucion_id": 1, "tipo": "auth.login", "actor_id": 10, "categoria": "TECNICA", "resultado": "EXITO"}
    _registrar(dict(base))
    _registrar(dict(base))

    assert EventoAuditoria.objects.filter(institucion_id=1).count() == 2


def test_dos_eventos_distintos_con_event_id_propio_se_auditan_los_dos():
    _registrar({"institucion_id": 1, "event_id": "a", "tipo": "auth.login", "actor_id": 10, "categoria": "TECNICA", "resultado": "EXITO"})
    _registrar({"institucion_id": 1, "event_id": "b", "tipo": "auth.login", "actor_id": 11, "categoria": "TECNICA", "resultado": "EXITO"})

    assert EventoAuditoria.objects.filter(institucion_id=1).count() == 2


def test_detalle_con_claves_sensibles_se_sanitiza_antes_de_guardar():
    _registrar(
        {
            "institucion_id": 1,
            "event_id": "c",
            "tipo": "usuario.login",
            "actor_id": 10,
            "categoria": "OPERATIVA",
            "resultado": "EXITO",
            "detalle": {"password": "no-debe-guardarse", "totp_secret": "tampoco"},
        }
    )
    evento = EventoAuditoria.objects.get(event_id="c")
    assert "password" not in evento.detalle
    assert "no-debe-guardarse" not in evento.detalle
    assert "totp_secret" not in evento.detalle


def test_consumir_reintenta_el_evento_si_registrar_falla_y_luego_lo_descarta_si_ya_existe(monkeypatch):
    """Extremo a extremo: consumir() (shared/event_bus.py, BE-4.4) reintenta
    automaticamente un evento que falla; cuando por fin se procesa, _registrar()
    sigue siendo idempotente (BE-4.7) aunque RabbitMQ lo haya reentregado."""
    import json

    intentos = {"n": 0}

    def _registrar_falla_la_primera_vez(mensaje):
        intentos["n"] += 1
        if intentos["n"] == 1:
            raise RuntimeError("fallo simulado de infraestructura")
        _registrar(mensaje)

    class _CanalFalso:
        def __init__(self):
            self.cola_mensajes = []

        def queue_declare(self, queue, durable=True):
            pass

        def basic_publish(self, exchange, routing_key, body, properties=None):
            self.cola_mensajes.append(json.loads(body))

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

    import shared.event_bus as event_bus

    canal = _CanalFalso()
    monkeypatch.setattr(event_bus, "_conexion", lambda: _ConexionFalsa(canal))

    consumir("audit.events", _registrar_falla_la_primera_vez)

    mensaje = {"institucion_id": 1, "event_id": "d", "tipo": "auth.login", "actor_id": 10, "categoria": "TECNICA", "resultado": "EXITO"}
    cuerpo = json.dumps(mensaje).encode()

    class _Metodo:
        delivery_tag = 1

    canal._callback(canal, _Metodo(), None, cuerpo)  # intento 1: falla, se reencola
    assert canal.cola_mensajes  # quedó republicado para reintentar
    assert EventoAuditoria.objects.filter(event_id="d").count() == 0

    siguiente = json.dumps(canal.cola_mensajes[-1]).encode()
    canal._callback(canal, _Metodo(), None, siguiente)  # intento 2: ya procesa bien

    assert EventoAuditoria.objects.filter(event_id="d").count() == 1
