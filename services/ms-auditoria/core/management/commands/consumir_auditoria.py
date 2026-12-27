"""Consume la cola `audit.events` de RabbitMQ y encadena cada evento con hash SHA-256
(RS-19, RS-20, RS-21). Correr con: python manage.py consumir_auditoria

Mensaje esperado en la cola (publicado por los otros servicios vía shared/event_bus.py):
    {
        "institucion_id": 4,       # 0 si es un evento global del sistema
        "categoria": "OPERATIVA",  # o "TECNICA"
        "tipo": "retiro.confirmado",
        "actor_id": 123,           # id del usuario que originó el evento, o null
        "ip_origen": "190.12.3.4", # IP desde donde se originó la acción, o null
        "resultado": "EXITO",      # o "FALLO"
        "detalle": {...}           # JSON sin secretos
    }
"""
import hashlib
import json
import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.ipv6 import clean_ipv6_address

from core.models import GLOBAL, HASH_INICIAL, EventoAuditoria, UltimoEventoConocido
from shared.event_bus import _sanitizar_detalle, consumir, publicar

logger = logging.getLogger(__name__)

COLA = "audit.events"
COLA_ALERTAS = "alertas.actividad_sospechosa"

# HU-36: "Como Administrador del Sistema quiero recibir alertas ante actividad
# sospechosa para reaccionar rápido." Regla simple: N fallos del mismo actor,
# en la misma institución, dentro de una ventana corta de tiempo.
UMBRAL_FALLOS_SOSPECHOSOS = 3
VENTANA_SOSPECHOSA = timedelta(minutes=5)


def _normalizar_ip(ip_origen):
    # #38: Django normaliza (comprime) una IPv6 al guardarla (GenericIPAddressField),
    # pero el hash se calculaba sobre el texto original recibido del mensaje. Si
    # llegaba una IPv6 sin comprimir, lo guardado y lo hasheado no coincidían y
    # verificar_cadena() reportaba una alteración falsa. Se normaliza aquí, ANTES
    # de hashear, con la misma función que usa el campo del modelo.
    if ip_origen and ":" in ip_origen:
        return clean_ipv6_address(ip_origen)
    return ip_origen


def _calcular_hash(
    institucion_id, secuencia, fecha, actor_id, categoria, tipo, resultado, ip_origen, detalle_json, hash_anterior
) -> str:
    # Se usa (institucion_id, secuencia) en vez del id autogenerado: así el hash se
    # calcula ANTES de guardar, y el modelo nunca necesita un update() posterior
    # (el manager de EventoAuditoria bloquea update()/bulk_update() a propósito).
    # Preimagen según BE-4.1: institucion_id, secuencia, fecha, actor, categoría,
    # tipo, resultado, IP, detalle y hash_anterior (en ese orden).
    # #38: antes se concatenaban los campos sin separador, lo que hacía ambiguo el
    # hash (p. ej. institucion_id=1/secuencia=23 vs institucion_id=12/secuencia=3
    # daban la misma preimagen). json.dumps con una lista escapa cada campo, así
    # que la preimagen ya no es ambigua.
    base = json.dumps(
        [
            institucion_id,
            secuencia,
            fecha.isoformat(),
            actor_id,
            categoria,
            tipo,
            resultado,
            ip_origen,
            detalle_json,
            hash_anterior,
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _contar_fallos_recientes(institucion_id, actor_id, hasta) -> int:
    desde = hasta - VENTANA_SOSPECHOSA
    return EventoAuditoria.objects.filter(
        institucion_id=institucion_id,
        actor_id=actor_id,
        resultado=EventoAuditoria.Resultado.FALLO,
        fecha__gte=desde,
        fecha__lte=hasta,
    ).count()


def _alertar_si_es_sospechoso(institucion_id, actor_id, fecha) -> None:
    """Publica una alerta (consumida luego por ms-notificaciones) si el mismo
    actor acumula UMBRAL_FALLOS_SOSPECHOSOS fallos en VENTANA_SOSPECHOSA.
    Se dispara una sola vez por racha (justo al llegar al umbral, no después).
    """
    if actor_id is None:
        return
    fallos = _contar_fallos_recientes(institucion_id, actor_id, fecha)
    if fallos != UMBRAL_FALLOS_SOSPECHOSOS:
        return
    try:
        publicar(
            COLA_ALERTAS,
            {
                "institucion_id": institucion_id,
                "actor_id": actor_id,
                "motivo": f"{fallos} eventos fallidos del mismo usuario en los últimos "
                f"{VENTANA_SOSPECHOSA.seconds // 60} minutos",
                "fecha": fecha.isoformat(),
            },
        )
    except Exception:
        # El evento original ya quedó guardado en la bitácora (RS-20); si RabbitMQ
        # está caído, se pierde solo la alerta en vivo, no la evidencia.
        logger.exception("No se pudo publicar la alerta de actividad sospechosa")


def _registrar(mensaje: dict) -> None:
    institucion_id = mensaje.get("institucion_id", GLOBAL)
    event_id = mensaje.get("event_id")

    with transaction.atomic():
        # BE-4.7: un reintento/reentrega de RabbitMQ no debe auditar el mismo hecho
        # dos veces (ni disparar una alerta de actividad sospechosa falsa por un
        # EXITO/FALLO duplicado). Sin event_id (mensaje antiguo o publicado sin el
        # helper versionado) no hay forma de saber que es repetido, así que se
        # registra igual.
        if event_id and EventoAuditoria.objects.filter(event_id=event_id).exists():
            logger.info("Evento %s ya auditado antes; se descarta el duplicado.", event_id)
            return

        # select_for_update bloquea la fila del último evento de esta institución,
        # así dos mensajes simultáneos no pueden bifurcar la cadena (ver RS-20).
        ultimo = (
            EventoAuditoria.objects.select_for_update()
            .filter(institucion_id=institucion_id)
            .order_by("-secuencia")
            .first()
        )
        siguiente_secuencia = (ultimo.secuencia + 1) if ultimo else 1
        hash_anterior = ultimo.hash_propio if ultimo else HASH_INICIAL

        fecha = timezone.now()
        # Defensa en profundidad (BE-4.2): aunque el publicador ya debería sanitizar
        # (ver shared/event_bus.publicar_evento_auditoria), ms-auditoria nunca debe
        # persistir una clave sensible, venga de donde venga el mensaje.
        detalle_json = json.dumps(_sanitizar_detalle(mensaje.get("detalle", {})))
        actor_id = mensaje.get("actor_id")
        tipo = mensaje["tipo"]
        categoria = mensaje.get("categoria", EventoAuditoria.Categoria.OPERATIVA)
        resultado = mensaje.get("resultado", EventoAuditoria.Resultado.EXITO)
        ip_origen = _normalizar_ip(mensaje.get("ip_origen"))

        hash_propio = _calcular_hash(
            institucion_id,
            siguiente_secuencia,
            fecha,
            actor_id,
            categoria,
            tipo,
            resultado,
            ip_origen,
            detalle_json,
            hash_anterior,
        )

        EventoAuditoria.objects.create(
            institucion_id=institucion_id,
            secuencia=siguiente_secuencia,
            categoria=categoria,
            tipo=tipo,
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado=resultado,
            detalle=detalle_json,
            fecha=fecha,
            hash_anterior=hash_anterior,
            hash_propio=hash_propio,
            event_id=event_id,
        )

        # #38: checkpoint en una tabla aparte, para detectar un TRUNCATE de
        # EventoAuditoria (ningún trigger de UPDATE/DELETE lo cubre).
        UltimoEventoConocido.objects.update_or_create(
            institucion_id=institucion_id,
            defaults={"ultima_secuencia": siguiente_secuencia, "ultimo_hash": hash_propio},
        )

    # Fuera de la transacción: HU-36, no debe hacer fallar el registro del evento
    # si RabbitMQ no está disponible para publicar la alerta.
    if resultado == EventoAuditoria.Resultado.FALLO:
        _alertar_si_es_sospechoso(institucion_id, actor_id, fecha)


class Command(BaseCommand):
    help = "Consume eventos de RabbitMQ y los encadena en la bitácora inmutable."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Escuchando la cola '{COLA}'..."))
        consumir(COLA, _registrar)
