"""Servicio central de notificaciones.

Orden garantizado: primero se GUARDA en la base, después se EMITE por Channels.
Si Redis no responde, el error se registra pero NO rompe el flujo: la notificación
ya está en la base y se puede ver por GET /api/v1/notificaciones/.
"""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.utils import timezone
from django.utils.html import strip_tags

from core.models import GLOBAL, DispositivoFCM, Notificacion

logger = logging.getLogger(__name__)

ADMIN_SISTEMA = "ADMIN_SISTEMA"

EVENTO_NUEVA = "notificacion.nueva"
GRUPO_ADMIN_SISTEMA = "rol_ADMIN_SISTEMA"


def grupo_usuario(usuario_id) -> str:
    return f"usuario_{usuario_id}"


def grupo_admin_escolar(institucion_id) -> str:
    return f"rol_ADMIN_ESCOLAR_{institucion_id}"


def _sanitizar(texto: str) -> str:
    """Quita cualquier etiqueta HTML (RS-23, XSS) del "cuerpo sanitizado" que pide
    el documento de arquitectura para Notificacion. El mensaje del
    monolito original decía hacer esto en un comentario, pero nunca llegó a
    implementarlo — por eso se agrega aquí de verdad."""
    return strip_tags(texto or "").strip()


def datos_notificacion(n: Notificacion) -> dict:
    return {
        "id": n.pk,
        "tipo": n.tipo,
        "titulo": n.titulo,
        "mensaje": n.mensaje,
        "referencia": n.referencia,
        "leida": n.leida,
        "creada_en": n.creada_en.isoformat() if n.creada_en else None,
    }


def crear_y_emitir_notificacion(
    *,
    destinatario_ids,
    institucion_id,
    tipo: str,
    titulo: str,
    mensaje: str,
    referencia: str = "",
    emisor_id=None,
    subevento: str = "",
    grupo: str | None = None,
    event_id: str | None = None,
) -> list[Notificacion]:
    """Guarda una notificación por destinatario y la publica en Channels (HU-25, HU-27).

    - `destinatario_ids`: un id o una lista de ids de usuario.
    - `grupo`: grupo de rol (p. ej. GRUPO_ADMIN_SISTEMA o grupo_admin_escolar(id)). Sin
      `grupo`, se publica en `usuario_{id}` de cada destinatario.
    - `event_id`: si un reintento/reentrega de RabbitMQ llama esto de nuevo con el
      mismo event_id, no se crea un segundo aviso (BE-4.7) para un destinatario
      que ya lo tenía.
    - El mensaje NUNCA debe llevar datos personales de menores (FDP_ETC.2).
    """
    if isinstance(destinatario_ids, int):
        destinatario_ids = [destinatario_ids]
    destinatario_ids = list(dict.fromkeys(destinatario_ids))

    ya_notificados = set()
    if event_id:
        ya_notificados = set(
            Notificacion.objects.filter(
                event_id=event_id, destinatario_id__in=destinatario_ids
            ).values_list("destinatario_id", flat=True)
        )

    creadas = [
        Notificacion.objects.create(
            institucion_id=GLOBAL if institucion_id is None else institucion_id,
            emisor_id=emisor_id,
            destinatario_id=destinatario_id,
            tipo=tipo,
            titulo=_sanitizar(titulo)[:200],
            mensaje=_sanitizar(mensaje)[:500],
            referencia=str(referencia)[:100],
            creada_en=timezone.now(),
            event_id=event_id,
        )
        for destinatario_id in destinatario_ids
        if destinatario_id not in ya_notificados
    ]
    if creadas:
        por_usuario = {str(n.destinatario_id): datos_notificacion(n) for n in creadas}
        if grupo:
            destinos = [(grupo, por_usuario)]
        else:
            destinos = [(grupo_usuario(uid), {uid: datos}) for uid, datos in por_usuario.items()]
        _emitir(destinos, subevento)
        _enviar_push_fcm(creadas)
    return creadas


_TEXTOS_PUSH_GENERICOS = {
    "retiro.confirmado": ("Retiro Escolar Seguro", "Retiro registrado"),
}
_TEXTO_PUSH_POR_DEFECTO = ("Retiro Escolar Seguro", "Tienes una notificación nueva.")


def _texto_push(tipo: str) -> tuple[str, str]:
    """El push de la pantalla bloqueada NUNCA lleva nombre del menor, quién lo
    retiró ni la hora (FDP_ETC.2, BE-4.3) -- a diferencia de `Notificacion.mensaje`,
    que sí guarda ese detalle para quien abre la app."""
    return _TEXTOS_PUSH_GENERICOS.get(tipo, _TEXTO_PUSH_POR_DEFECTO)


def _enviar_push_fcm(creadas: list[Notificacion]) -> None:
    """Además del WebSocket, intenta un push de FCM a los dispositivos registrados
    de cada destinatario (HU-25, ver documento de arquitectura: "push FCM" si no
    tiene la app abierta, WebSocket si la tiene). Nunca bloquea ni rompe la
    notificación si Firebase no está configurado o un token falla (core/fcm.py).

    Los envíos a Firebase son llamadas de red bloqueantes (SDK síncrono); si un
    destinatario tiene varios dispositivos, se mandan en paralelo (hilos) en vez
    de uno por uno, para no multiplicar la latencia del flujo que crea la
    notificación."""
    from concurrent.futures import ThreadPoolExecutor

    from core.fcm import enviar_push

    por_destinatario = {n.destinatario_id: n for n in creadas}
    dispositivos = list(DispositivoFCM.objects.filter(usuario_id__in=por_destinatario.keys()))
    if not dispositivos:
        return

    def _enviar_a(dispositivo: DispositivoFCM) -> None:
        notificacion = por_destinatario[dispositivo.usuario_id]
        titulo_push, cuerpo_push = _texto_push(notificacion.tipo)
        enviar_push(
            dispositivo.token,
            titulo_push,
            cuerpo_push,
            data={
                "tipo": notificacion.tipo,
                "referencia": notificacion.referencia,
                "notificacion_id": str(notificacion.pk),
            },
        )

    with ThreadPoolExecutor(max_workers=min(8, len(dispositivos))) as executor:
        list(executor.map(_enviar_a, dispositivos))


def registrar_dispositivo_fcm(usuario_id, token: str) -> DispositivoFCM:
    DispositivoFCM.objects.filter(token=token).exclude(usuario_id=usuario_id).delete()
    dispositivo, _ = DispositivoFCM.objects.update_or_create(token=token, defaults={"usuario_id": usuario_id})
    return dispositivo


def eliminar_dispositivo_fcm(usuario_id, token: str) -> int:
    borrados, _ = DispositivoFCM.objects.filter(usuario_id=usuario_id, token=token).delete()
    return borrados


def _emitir(destinos, subevento) -> None:
    try:
        capa = get_channel_layer()
        if capa is None:
            return
        for grupo, por_usuario in destinos:
            async_to_sync(capa.group_send)(
                grupo,
                {
                    "type": "notificacion.mensaje",  # -> NotificacionesConsumer.notificacion_mensaje
                    "evento": EVENTO_NUEVA,
                    "subevento": subevento,
                    "por_usuario": por_usuario,
                },
            )
    except Exception:  # noqa: BLE001 - un fallo de Redis no debe romper la operación de negocio
        logger.exception("No se pudo emitir la notificación en tiempo real (queda guardada en la base).")


def notificaciones_de(usuario_id):
    return Notificacion.objects.filter(destinatario_id=usuario_id)


def marcar_leida(usuario_id, notificacion_id):
    """Devuelve la notificación, o None si no existe o NO es del usuario (HU-26)."""
    notificacion = notificaciones_de(usuario_id).filter(pk=notificacion_id).first()
    if notificacion and not notificacion.leida:
        notificacion.leida = True
        notificacion.leida_en = timezone.now()
        notificacion.save(update_fields=["leida", "leida_en"])
    return notificacion


def marcar_todas_leidas(usuario_id) -> int:
    return notificaciones_de(usuario_id).filter(leida=False).update(leida=True, leida_en=timezone.now())
