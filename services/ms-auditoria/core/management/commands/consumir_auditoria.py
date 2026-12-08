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

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import GLOBAL, HASH_INICIAL, EventoAuditoria
from shared.event_bus import consumir

COLA = "audit.events"


def _calcular_hash(institucion_id, secuencia, fecha, actor_id, tipo, detalle_json, hash_anterior) -> str:
    # Se usa (institucion_id, secuencia) en vez del id autogenerado: así el hash se
    # calcula ANTES de guardar, y el modelo nunca necesita un update() posterior
    # (el manager de EventoAuditoria bloquea update()/bulk_update() a propósito).
    base = f"{institucion_id}{secuencia}{fecha.isoformat()}{actor_id}{tipo}{detalle_json}{hash_anterior}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _registrar(mensaje: dict) -> None:
    institucion_id = mensaje.get("institucion_id", GLOBAL)

    with transaction.atomic():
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
        detalle_json = json.dumps(mensaje.get("detalle", {}))
        actor_id = mensaje.get("actor_id")
        tipo = mensaje["tipo"]

        hash_propio = _calcular_hash(
            institucion_id, siguiente_secuencia, fecha, actor_id, tipo, detalle_json, hash_anterior
        )

        EventoAuditoria.objects.create(
            institucion_id=institucion_id,
            secuencia=siguiente_secuencia,
            categoria=mensaje.get("categoria", EventoAuditoria.Categoria.OPERATIVA),
            tipo=tipo,
            actor_id=actor_id,
            ip_origen=mensaje.get("ip_origen"),
            resultado=mensaje.get("resultado", EventoAuditoria.Resultado.EXITO),
            detalle=detalle_json,
            fecha=fecha,
            hash_anterior=hash_anterior,
            hash_propio=hash_propio,
        )


class Command(BaseCommand):
    help = "Consume eventos de RabbitMQ y los encadena en la bitácora inmutable."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Escuchando la cola '{COLA}'..."))
        consumir(COLA, _registrar)
