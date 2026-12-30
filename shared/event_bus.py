"""Helpers mínimos para publicar y consumir eventos de dominio en RabbitMQ.

Uso típico (ms-retiros publica, ms-auditoria y ms-notificaciones consumen):

    from shared.event_bus import publicar
    publicar("retiro.confirmado", {"retiro_id": 123, "institucion_id": 4})

    from shared.event_bus import consumir
    def manejar(evento):
        ...
    consumir("audit.events", manejar)  # bloquea el proceso; úsalo en un management command aparte
"""
import json
import logging
import uuid

import pika
from django.conf import settings

logger = logging.getLogger(__name__)

# Las colas del contrato de eventos (BE-4.4). Cada consumidor sigue declarando su
# propia constante local con el mismo literal (consumir_auditoria.py, autorizaciones.py
# en ms-cuidadores, eventos.py en ms-instituciones, etc.); estas existen para que el
# contrato tenga un solo lugar canónico donde leerse.
COLA_AUDITORIA = "audit.events"
COLA_NOTIFICACIONES = "notificaciones.eventos"
COLA_ALERTAS = "alertas.actividad_sospechosa"
# `membresia.desactivada` y `autorizacion.revocada` viajan por estas dos (acordado en
# el hilo del #41 entre @EveRocha11, @Claudio-Oumar y @alison2704): una copia por
# servicio receptor, no la misma cola para ambos.
COLA_REVOCACIONES_RETIROS = "retiros.revocaciones"  # la consume ms-retiros (BE-3.3)
COLA_REVOCACIONES_AUTH = "auth.revocaciones"  # la consume ms-auth

VERSION_EVENTO = "1.0"
MAX_REINTENTOS = 3

# Catálogo mínimo de `tipo` de evento que el ecosistema debe poder emitir/consumir
# (BE-4.4). No es exhaustivo ni cerrado: un servicio puede emitir otros tipos propios;
# esta lista es el mínimo que el contrato garantiza entre servicios.
CATALOGO_EVENTOS_MINIMO = frozenset(
    {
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
)

_CLAVES_SENSIBLES = frozenset(
    {
        "contrasena",
        "password",
        "token",
        "secret",
        "totp_secret",
        "fernet_key",
        "access_token",
        "refresh_token",
        "clave_temporal",
        "codigo_totp",
    }
)


class ErrorPublicacionEvento(RuntimeError):
    """Error al publicar un evento obligatorio en el bus de mensajería o sincronizar estado."""


def ip_cliente(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    remote = request.META.get("REMOTE_ADDR")
    return str(remote).strip()[:45] if remote else None


def _sanitizar_valor(valor):
    # #39: _sanitizar_detalle solo limpiaba el primer nivel; un secreto anidado
    # (p. ej. {"datos": {"password": "..."}}) pasaba igual. Se recorre también
    # dentro de diccionarios y listas.
    if isinstance(valor, dict):
        return _sanitizar_detalle(valor)
    if isinstance(valor, list):
        return [_sanitizar_valor(v) for v in valor]
    return valor


def _sanitizar_detalle(detalle: dict | None) -> dict:
    if not detalle:
        return {}
    return {
        clave: _sanitizar_valor(valor)
        for clave, valor in detalle.items()
        if str(clave).lower() not in _CLAVES_SENSIBLES
    }


# El socket de pika ya corta solo. Si el broker acepta y luego bloquea la conexión,
# sin este tope el publicador espera para siempre. La URL puede fijar otro valor.
ESPERA_BROKER_BLOQUEADO_SEGUNDOS = 10


def _parametros() -> pika.URLParameters:
    parametros = pika.URLParameters(settings.RABBITMQ_URL)
    if parametros.blocked_connection_timeout is None:
        parametros.blocked_connection_timeout = ESPERA_BROKER_BLOQUEADO_SEGUNDOS
    return parametros


def _conexion() -> pika.BlockingConnection:
    return pika.BlockingConnection(_parametros())


def publicar(cola: str, evento: dict) -> dict:
    """Publica `evento` en `cola`. Si el dict no trae ya `event_id`/`version` (algunos
    publicadores arman los suyos propios), se los agrega aquí para que TODO evento
    publicado por el ecosistema quede versionado e identificado de forma única
    (BE-4.4), sin obligar a cada publicador a hacerlo a mano. Devuelve el evento tal
    como se publicó (con esos campos ya puestos), por si el llamador quiere loguearlo.
    """
    if "event_id" not in evento:
        evento = {"event_id": str(uuid.uuid4()), "version": VERSION_EVENTO, **evento}

    conexion = _conexion()
    try:
        canal = conexion.channel()
        canal.queue_declare(queue=cola, durable=True)
        canal.basic_publish(
            exchange="",
            routing_key=cola,
            body=json.dumps(evento),
            properties=pika.BasicProperties(delivery_mode=2),
        )
    finally:
        conexion.close()
    return evento


def publicar_evento_auditoria(
    *,
    institucion_id: int,
    categoria: str,
    tipo: str,
    actor_id: int | None,
    ip_origen: str | None = None,
    resultado: str = "EXITO",
    detalle: dict | None = None,
    obligatorio: bool = False,
) -> str:
    """Publica un evento versionado e idempotente en `audit.events`."""
    event_id = str(uuid.uuid4())
    detalle_limpio = _sanitizar_detalle(detalle)
    evento = {
        "version": VERSION_EVENTO,
        "event_id": event_id,
        "institucion_id": institucion_id,
        "categoria": categoria,
        "tipo": tipo,
        "actor_id": actor_id,
        "ip_origen": ip_origen,
        "resultado": resultado,
        "detalle": {
            "version": VERSION_EVENTO,
            "event_id": event_id,
            **detalle_limpio,
        },
    }
    try:
        publicar(COLA_AUDITORIA, evento)
    except Exception as exc:  # noqa: BLE001
        if obligatorio:
            logger.error(
                "No se pudo publicar evento obligatorio %s (event_id=%s) en %s.",
                tipo,
                event_id,
                COLA_AUDITORIA,
                exc_info=True,
            )
            raise ErrorPublicacionEvento(
                "No se pudo publicar el evento obligatorio de auditoría."
            ) from exc
        logger.warning(
            "No se pudo publicar evento %s (event_id=%s) en %s; la operación local continuó.",
            tipo,
            event_id,
            COLA_AUDITORIA,
            exc_info=True,
        )
    return event_id


def consumir(cola: str, callback, *, cola_dlq: str | None = None, max_reintentos: int = MAX_REINTENTOS) -> None:
    """Consume `cola` y llama `callback(evento)` por cada mensaje (BE-4.4).

    Si `callback` lanza una excepción, el evento se reintenta republicándolo en la
    misma cola con un contador (`_reintentos`) incrementado, hasta `max_reintentos`
    veces; al agotarlos, se envía a la cola de dead-letter (`<cola>.dlq` por defecto,
    o `cola_dlq`) en vez de perderse o bloquear el consumidor para siempre.
    """
    cola_dlq = cola_dlq or f"{cola}.dlq"
    conexion = _conexion()
    canal = conexion.channel()
    canal.queue_declare(queue=cola, durable=True)
    canal.queue_declare(queue=cola_dlq, durable=True)

    def _enviar_directo_a_dlq(ch, body, motivo: str) -> None:
        logger.error(
            "Mensaje descartado en '%s': %s. Se envia a '%s' con su contenido original, sin reintentos.",
            cola, motivo, cola_dlq,
        )
        ch.basic_publish(
            exchange="",
            routing_key=cola_dlq,
            body=body,
            properties=pika.BasicProperties(delivery_mode=2),
        )

    def _envoltorio(ch, method, properties, body):
        # #41: antes, json.loads(body) estaba fuera del try/except de abajo. Un
        # mensaje que no fuera JSON valido (o que fuera JSON pero no un objeto,
        # p. ej. una lista) tumbaba el consumidor en vez de ir a la DLQ.
        try:
            evento = json.loads(body)
        except (ValueError, TypeError, RecursionError):
            # #84: un JSON con miles de niveles anidados agota la pila de json.loads
            # con RecursionError, que no caía en (ValueError, TypeError) y tumbaba
            # el consumidor igual que un JSON invalido.
            _enviar_directo_a_dlq(ch, body, "no es JSON valido")
            ch.basic_ack(delivery_tag=method.delivery_tag)
            return
        if not isinstance(evento, dict):
            _enviar_directo_a_dlq(ch, body, f"no es un objeto JSON (es {type(evento).__name__})")
            ch.basic_ack(delivery_tag=method.delivery_tag)
            return

        try:
            callback(evento)
        except Exception:  # noqa: BLE001 - un evento malo no debe tumbar el consumidor
            reintentos_previos = evento.get("_reintentos", 0)
            # #84: un `_reintentos` que no sea un entero valido (otro tipo, negativo o
            # ya mayor a max_reintentos) tumbaba el consumidor en el `+ 1` de abajo, o
            # dejaba el mensaje reintentandose casi sin fin. Si no es confiable, se
            # manda directo a la DLQ en vez de confiar en el contador del propio mensaje.
            if (
                isinstance(reintentos_previos, bool)
                or not isinstance(reintentos_previos, int)
                or not (0 <= reintentos_previos <= max_reintentos)
            ):
                logger.exception(
                    "Evento %s con _reintentos invalido (%r) en '%s'; se envia a '%s' sin reintentar.",
                    evento.get("event_id"), reintentos_previos, cola, cola_dlq,
                )
                ch.basic_publish(
                    exchange="",
                    routing_key=cola_dlq,
                    body=json.dumps(evento),
                    properties=pika.BasicProperties(delivery_mode=2),
                )
                ch.basic_ack(delivery_tag=method.delivery_tag)
                return
            reintentos = reintentos_previos + 1
            evento["_reintentos"] = reintentos
            if reintentos > max_reintentos:
                logger.exception(
                    "Evento %s agotó %s reintentos en '%s'; se envía a '%s'.",
                    evento.get("event_id"), max_reintentos, cola, cola_dlq,
                )
                ch.basic_publish(
                    exchange="",
                    routing_key=cola_dlq,
                    body=json.dumps(evento),
                    properties=pika.BasicProperties(delivery_mode=2),
                )
            else:
                logger.warning(
                    "Reintento %s/%s para el evento %s en '%s'.",
                    reintentos, max_reintentos, evento.get("event_id"), cola, exc_info=True,
                )
                ch.basic_publish(
                    exchange="",
                    routing_key=cola,
                    body=json.dumps(evento),
                    properties=pika.BasicProperties(delivery_mode=2),
                )
        ch.basic_ack(delivery_tag=method.delivery_tag)

    canal.basic_qos(prefetch_count=1)
    canal.basic_consume(queue=cola, on_message_callback=_envoltorio)
    canal.start_consuming()
