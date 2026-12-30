"""Publicación recuperable de `pase.emitido` y `retiro.confirmado` (#36).

El aviso se guarda en la misma transacción que el pase o el retiro. Al confirmarse se intenta
enviar fuera del hilo de la petición: abrir RabbitMQ no debe retrasar la respuesta. Si no
responde, `enviar_avisos` lo reintenta. Dos envíos a la vez no publican la misma fila. Si el
proceso muere después de que el broker aceptó y antes de borrar, el reintento repite el mismo
`event_id`.

El texto de la pantalla bloqueada lo arma `ms-notificaciones` a partir del `tipo`. Este
productor no lo escribe. El cuerpo lleva identificadores y una frase genérica, sin nombre,
cédula, token, hash ni clave de foto. `pase.emitido` va a la cuenta que pidió el pase
(`emisor_id`). `retiro.confirmado` va a la cuenta del padre que pidió la autorización,
retire quien retire. Si ese perfil ya no es un padre activo, queda la auditoría y no el aviso.
"""
import json
import logging
import threading
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from retiros.models import AvisoPendiente
from shared import event_bus

logger = logging.getLogger(__name__)
# Tope de la petición. Si no hay cupo, la fila queda y la reintenta ms-retiros-avisos.
_cupo = threading.BoundedSemaphore(settings.AVISOS_HILOS_MAX)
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


def anotar_retiro(
    pase, filas, *, actor_id: int | None, ip_origen: str | None, destinatario_id: int | None,
) -> None:
    """Un aviso por entrega, no por estudiante. Debe llamarse dentro de la transacción del retiro.

    `destinatario_id` es la cuenta del padre. None deja la auditoría y no encola el aviso.
    """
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
        destinatario_id=destinatario_id,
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
    """Hilo propio: la conexión de la petición no se cierra ni se comparte.

    Sin cupo no se abre otro hilo. La fila ya está guardada y la publica el worker.
    """
    if not _cupo.acquire(blocking=False):
        return

    def trabajo():
        close_old_connections()
        try:
            objetivo()
        finally:
            close_old_connections()
            if connection.vendor != "sqlite":
                _cupo.release()

    hilo = threading.Thread(target=trabajo, daemon=True)
    hilo.start()
    # La suite usa SQLite en memoria. Esperar deja el envío visible en la misma prueba.
    if connection.vendor == "sqlite":
        try:
            hilo.join()
        finally:
            _cupo.release()


def _reclamar(aviso, vencido):
    """Marca la fila con la hora de este intento. Si el proceso muere, el arriendo vence."""
    marca = timezone.now()
    tomado = (
        AvisoPendiente.objects.filter(pk=aviso.pk, detenido=False)
        .filter(Q(reclamado_en__isnull=True) | Q(reclamado_en__lt=vencido))
        .update(reclamado_en=marca, intentos=F("intentos") + 1)
        == 1
    )
    return marca if tomado else None


def _soltar(pk: int, marca) -> None:
    AvisoPendiente.objects.filter(pk=pk, reclamado_en=marca).update(reclamado_en=None)


def _apartar_si_el_cuerpo_no_sirve(aviso, marca) -> None:
    intento = AvisoPendiente.objects.filter(pk=aviso.pk, reclamado_en=marca).values_list("intentos", flat=True).first()
    if intento is None:
        return
    if intento >= settings.AVISOS_MAX_INTENTOS_CUERPO:
        AvisoPendiente.objects.filter(pk=aviso.pk, reclamado_en=marca).update(detenido=True, reclamado_en=None)
        logger.error(
            "Aviso apartado (aviso_id=%s, cola=%s): el cuerpo no se puede publicar.",
            aviso.pk,
            aviso.cola,
        )
        return
    _soltar(aviso.pk, marca)
    logger.warning(
        "Aviso con cuerpo ilegible (aviso_id=%s, cola=%s, intentos=%s); se reintentará.",
        aviso.pk,
        aviso.cola,
        intento,
    )


def enviar(ids: list[int] | None = None, *, lote: int | None = None) -> int:
    """Publica los avisos libres, del más antiguo al más nuevo, y borra los que salen.

    Con `ids`, solo esos. Un fallo de red detiene la ronda: el resto tampoco saldría. Un cuerpo
    ilegible no frena a los demás; al agotar los intentos queda apartado. Nunca lanza: el hecho
    ya quedó guardado. Devuelve cuántos salieron.

    El confirm del broker vive en `shared/event_bus.publicar` (#41). Si el proceso muere después
    de que el broker aceptó y antes de borrar, el reintento repite el mismo `event_id`.
    """
    if lote is None:
        lote = settings.AVISOS_LOTE
    vencido = timezone.now() - timedelta(seconds=settings.AVISOS_ARRENDAMIENTO_SEGUNDOS)
    pendientes = (
        AvisoPendiente.objects.filter(detenido=False)
        .filter(Q(reclamado_en__isnull=True) | Q(reclamado_en__lt=vencido))
        .order_by("pk")
    )
    if ids is not None:
        pendientes = pendientes.filter(pk__in=ids)
    enviados = 0
    for aviso in list(pendientes[:lote]):
        marca = _reclamar(aviso, vencido)
        if marca is None:
            continue
        try:
            cuerpo = json.loads(aviso.cuerpo)
        except json.JSONDecodeError:
            _apartar_si_el_cuerpo_no_sirve(aviso, marca)
            continue
        if not isinstance(cuerpo, dict):
            _apartar_si_el_cuerpo_no_sirve(aviso, marca)
            continue
        try:
            event_bus.publicar(aviso.cola, cuerpo)
        except Exception as exc:  # noqa: BLE001 - el hecho ya está guardado; el aviso espera
            _soltar(aviso.pk, marca)
            logger.warning(
                "Aviso pendiente sin enviar (aviso_id=%s, cola=%s, causa=%s); se reintentará.",
                aviso.pk,
                aviso.cola,
                type(exc).__name__,
            )
            return enviados
        AvisoPendiente.objects.filter(pk=aviso.pk, reclamado_en=marca).delete()
        enviados += 1
    return enviados
