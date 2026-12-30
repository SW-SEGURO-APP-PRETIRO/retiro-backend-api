"""Publicación recuperable de `pase.emitido` y `retiro.confirmado` (#36).

El aviso se guarda en la misma transacción que el pase o el retiro. Al confirmarse se intenta
enviar fuera del hilo de la petición: abrir RabbitMQ no debe retrasar la respuesta. Si no
responde, `enviar_avisos` lo reintenta. Las dos colas llevan el mismo
`event_id`: una copia repetida no crea otra auditoría ni otro aviso.

El texto de la pantalla bloqueada lo arma `ms-notificaciones` a partir del `tipo`. Este
productor no lo escribe. El cuerpo solo lleva identificadores y una frase genérica, sin
nombre, cédula, token, hash ni clave de foto. El destinatario es la cuenta que pidió el pase
(`emisor_id`): es el único usuario que guarda este servicio.
"""
import json
import logging
import threading
import uuid

from django.db import DatabaseError, close_old_connections, transaction
from django.db.models import F

from retiros.models import AvisoPendiente
from shared import event_bus

logger = logging.getLogger(__name__)

LOTE = 100
# Frases de la bandeja. No son el push: ese texto sale de `tipo` en ms-notificaciones.
_FRASES = {
    "pase.emitido": ("Pase emitido", "Pase emitido"),
    "retiro.confirmado": ("Retiro registrado", "Retiro registrado"),
}


def anotar_pase(pase, estudiantes: list[tuple[int, int]], *, actor_id: int | None, ip_origen: str | None) -> None:
    """Debe llamarse dentro de la transacción que crea el pase. Mostrarlo de nuevo no pasa por aquí."""
    detalle = {
        "pase_id": pase.pk,
        "tipo_pase": pase.tipo,
        "sesion_id": pase.sesion_id,
        "cuidador_id": pase.cuidador_id,
        "numero_rotacion": pase.numero_rotacion,
        "estudiante_ids": [estudiante_id for estudiante_id, _ in estudiantes],
        "autorizacion_ids": [autorizacion_id for _, autorizacion_id in estudiantes],
        "emisor_id": pase.emisor_id,
    }
    _encolar(
        f"pase.emitido:{pase.pk}",
        tipo="pase.emitido",
        institucion_id=pase.institucion_id,
        actor_id=actor_id,
        ip_origen=ip_origen,
        destinatario_id=pase.emisor_id,
        referencia=f"pase:{pase.pk}",
        detalle=detalle,
    )


def anotar_retiro(pase, filas, *, actor_id: int | None, ip_origen: str | None) -> None:
    """Un aviso por entrega, no por estudiante. Debe llamarse dentro de la transacción del retiro."""
    dia = filas[0].fecha_local.isoformat()
    detalle = {
        "pase_id": pase.pk,
        "cuidador_id": pase.cuidador_id,
        "emisor_id": pase.emisor_id,
        "retiro_ids": [fila.pk for fila in filas],
        "estudiante_ids": [fila.estudiante_id for fila in filas],
        "guardia_perfil_id": filas[0].guardia_perfil_id,
        "puerta_id": filas[0].puerta_id,
        "fecha_hora": filas[0].fecha_hora.isoformat(),
        "fecha_local": dia,
    }
    _encolar(
        f"retiro.confirmado:{pase.pk}:{dia}",
        tipo="retiro.confirmado",
        institucion_id=pase.institucion_id,
        actor_id=actor_id,
        ip_origen=ip_origen,
        destinatario_id=pase.emisor_id,
        referencia=f"retiro:{pase.pk}:{dia}",
        detalle=detalle,
    )


def _encolar(
    clave: str,
    *,
    tipo: str,
    institucion_id: int,
    actor_id: int | None,
    ip_origen: str | None,
    destinatario_id: int | None,
    referencia: str,
    detalle: dict,
) -> None:
    event_id = str(uuid.uuid4())
    titulo, mensaje = _FRASES[tipo]
    comun = {
        "event_id": event_id,
        "version": event_bus.VERSION_EVENTO,
        "tipo": tipo,
        "institucion_id": int(institucion_id),
        "detalle": detalle,
    }
    cuerpos = {
        event_bus.COLA_AUDITORIA: {
            **comun,
            "categoria": "OPERATIVA",
            "actor_id": actor_id,
            "ip_origen": ip_origen,
            "resultado": "EXITO",
        },
    }
    if destinatario_id is not None:
        # El consumidor actual exige título y mensaje. No son el texto del push.
        cuerpos[event_bus.COLA_NOTIFICACIONES] = {
            **comun,
            "destinatario_ids": [int(destinatario_id)],
            "titulo": titulo,
            "mensaje": mensaje,
            "referencia": referencia,
            "emisor_id": None,
        }
    ids = [
        AvisoPendiente.objects.create(cola=cola, clave=clave, cuerpo=json.dumps(cuerpo)).pk
        for cola, cuerpo in cuerpos.items()
    ]
    transaction.on_commit(lambda: _enviar_tras_guardar(ids))


def _enviar_tras_guardar(ids: list[int]) -> None:
    """El pase o el retiro ya están confirmados. Publicar no debe frenar la respuesta.

    `enviar` atrapa los fallos de RabbitMQ. `_enviar_sin_tumbar` cubre los de la base al anotar
    el intento o borrar el aviso. Lo que no salga lo reintenta `enviar_avisos`.
    """
    _en_segundo_plano(lambda: _enviar_sin_tumbar(ids))


def _enviar_sin_tumbar(ids: list[int]) -> None:
    try:
        enviar(ids)
    except DatabaseError as exc:
        logger.warning("Avisos sin enviar tras guardar (causa=%s); los reintentará el worker.", type(exc).__name__)


def _en_segundo_plano(objetivo) -> None:
    """Hilo propio: la conexión de la petición no se cierra ni se comparte."""

    def trabajo():
        close_old_connections()
        try:
            objetivo()
        finally:
            close_old_connections()

    threading.Thread(target=trabajo, daemon=True).start()


def enviar(ids: list[int] | None = None, *, lote: int = LOTE) -> int:
    """Publica los avisos pendientes, del más antiguo al más nuevo, y borra los que salen.

    Con `ids`, solo esos. Se detiene en el primer fallo: si RabbitMQ no responde, el resto
    tampoco saldría. Nunca lanza la excepción de RabbitMQ: el hecho ya quedó guardado.
    Devuelve cuántos salieron.
    """
    pendientes = AvisoPendiente.objects.order_by("pk")
    if ids is not None:
        pendientes = pendientes.filter(pk__in=ids)
    enviados = 0
    for aviso in pendientes[:lote]:
        try:
            event_bus.publicar(aviso.cola, json.loads(aviso.cuerpo))
        except Exception as exc:  # noqa: BLE001 - cualquier fallo deja el aviso para el reintento
            AvisoPendiente.objects.filter(pk=aviso.pk).update(intentos=F("intentos") + 1)
            # Sin el cuerpo: solo ids de la fila y la causa.
            logger.warning(
                "Aviso pendiente sin enviar (aviso_id=%s, cola=%s, causa=%s); se reintentará.",
                aviso.pk,
                aviso.cola,
                type(exc).__name__,
            )
            return enviados
        AvisoPendiente.objects.filter(pk=aviso.pk).delete()
        enviados += 1
    return enviados
