"""Servicio central de notificaciones, chat y presencia.

Orden garantizado: primero se GUARDA en la base, después se EMITE por Channels.
Si Redis no responde, el error se registra pero NO rompe el flujo: la notificación
ya está en la base y se puede ver por GET /api/v1/notificaciones/.

Portado desde el monolito (src/apps/chat/services.py). Diferencia importante: ahí
el chat podía mostrar nombres/roles porque Usuario e Institucion vivían en la misma
base; aquí ms-notificaciones NO tiene acceso a esas tablas (viven en ms-auth/
ms-identidades), así que el chat trabaja solo con ids —
el frontend ya tiene el directorio de usuarios cargado y resuelve los nombres ahí.
"""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone
from django.utils.html import strip_tags

from core.models import (
    GLOBAL,
    DispositivoFCM,
    LecturaMensajeChat,
    MensajeChat,
    Notificacion,
    SalaChat,
    SalaParticipante,
)

logger = logging.getLogger(__name__)

EVENTO_CHAT_MENSAJE = "chat.mensaje"
ADMIN_SISTEMA = "ADMIN_SISTEMA"

EVENTO_NUEVA = "notificacion.nueva"
GRUPO_ADMIN_SISTEMA = "rol_ADMIN_SISTEMA"


def grupo_usuario(usuario_id) -> str:
    return f"usuario_{usuario_id}"


def grupo_admin_escolar(institucion_id) -> str:
    return f"rol_ADMIN_ESCOLAR_{institucion_id}"


def grupo_presencia(institucion_id) -> str:
    return f"presencia_{institucion_id}"


def clave_presencia(usuario_id) -> str:
    return f"presencia:{usuario_id}"


def _sanitizar(texto: str) -> str:
    """Quita cualquier etiqueta HTML (RS-23, XSS) del "cuerpo sanitizado" que pide
    el documento de arquitectura para Notificacion y MensajeChat. El mensaje del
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


# ---------------------------------------------------------------------------- Chat (salas y mensajes)
def _asegurar_sala_general(institucion_id) -> SalaChat:
    sala, _ = SalaChat.objects.get_or_create(
        institucion_id=institucion_id,
        tipo=SalaChat.Tipo.GENERAL,
        defaults={"nombre": f"Sala general · institución {institucion_id}"[:100]},
    )
    return sala


def listar_salas_de(user, institucion_id=None):
    """Salas Generales visibles para el usuario (HU-27/HU-28 dependen de esto para el chat).

    ADMIN_SISTEMA: si pasa `institucion_id`, la crea/devuelve; si no, devuelve las que ya
    existen (no se enumeran todas las instituciones: ms-notificaciones no tiene ese catálogo).
    Los demás: solo la General de su propia institución.
    """
    if user.rol == ADMIN_SISTEMA:
        if institucion_id:
            return [_asegurar_sala_general(institucion_id)]
        return list(SalaChat.objects.filter(tipo=SalaChat.Tipo.GENERAL).order_by("institucion_id", "id"))
    if not user.institucion_id:
        return []
    return [_asegurar_sala_general(user.institucion_id)]


def adjuntar_ultimo_mensaje(salas: list[SalaChat]) -> None:
    """Carga el último mensaje de cada sala en una sola consulta y lo cachea en
    cada objeto (`_ultimo_mensaje_cache`, leído por SalaChatSerializer), en vez de
    una consulta por sala al serializar una lista (N+1)."""
    if not salas:
        return
    ids = [sala.pk for sala in salas]
    ultimos: dict[int, MensajeChat] = {}
    mensajes = MensajeChat.objects.filter(sala_id__in=ids).order_by("sala_id", "-enviado_en", "-id")
    for mensaje in mensajes:
        ultimos.setdefault(mensaje.sala_id, mensaje)
    for sala in salas:
        sala._ultimo_mensaje_cache = ultimos.get(sala.pk)


def usuario_puede_acceder_sala(user, sala) -> bool:
    if sala.tipo == SalaChat.Tipo.GENERAL:
        if user.rol == ADMIN_SISTEMA:
            return True
        return bool(user.institucion_id and sala.institucion_id == user.institucion_id)
    return SalaParticipante.objects.filter(sala=sala, usuario_id=user.id).exists()


def crear_o_obtener_sala_privada(user, destinatario_id, nombre="", institucion_id=None) -> SalaChat:
    if destinatario_id == user.id:
        raise ValueError("No puedes iniciar una conversación privada contigo mismo.")

    inst_id = institucion_id if user.rol == ADMIN_SISTEMA else user.institucion_id
    inst_id = GLOBAL if inst_id is None else inst_id

    mis_salas = set(SalaParticipante.objects.filter(usuario_id=user.id).values_list("sala_id", flat=True))
    sus_salas = set(SalaParticipante.objects.filter(usuario_id=destinatario_id).values_list("sala_id", flat=True))
    existente = (
        SalaChat.objects.filter(pk__in=mis_salas & sus_salas, tipo=SalaChat.Tipo.PRIVADA, institucion_id=inst_id)
        .first()
    )
    if existente:
        return existente

    etiqueta = _sanitizar(nombre)[:100] or f"Conversación {user.id}-{destinatario_id}"
    with transaction.atomic():
        sala = SalaChat.objects.create(institucion_id=inst_id, tipo=SalaChat.Tipo.PRIVADA, nombre=etiqueta)
        SalaParticipante.objects.create(institucion_id=inst_id, sala=sala, usuario_id=user.id)
        SalaParticipante.objects.create(institucion_id=inst_id, sala=sala, usuario_id=destinatario_id)
    return sala


def listar_contactos_chat(user) -> list[int]:
    """Ids de los usuarios con quienes `user` ya comparte alguna sala (general o privada).

    Sin acceso a la tabla Usuario no hay nombres/roles que mostrar aquí: el frontend ya
    tiene el directorio de usuarios publicado por backend y resuelve esos ids a nombres.
    """
    mis_salas = SalaParticipante.objects.filter(usuario_id=user.id).values_list("sala_id", flat=True)
    ids = (
        SalaParticipante.objects.filter(sala_id__in=mis_salas)
        .exclude(usuario_id=user.id)
        .values_list("usuario_id", flat=True)
        .distinct()
    )
    return sorted(set(ids))


def _resolver_sala(user, sala_id=None, institucion_id=None) -> SalaChat | None:
    if sala_id is not None:
        return SalaChat.objects.filter(pk=sala_id).first()
    inst_id = institucion_id if user.rol == ADMIN_SISTEMA else user.institucion_id
    if not inst_id:
        return None
    return SalaChat.objects.filter(institucion_id=inst_id, tipo=SalaChat.Tipo.GENERAL).first()


def listar_mensajes_sala(user, sala_id=None, institucion_id=None, limite=100):
    if sala_id is None:
        inst_id = institucion_id if user.rol == ADMIN_SISTEMA else user.institucion_id
        sala = _asegurar_sala_general(inst_id) if inst_id else None
    else:
        sala = _resolver_sala(user, sala_id=sala_id)
    if not sala or not usuario_puede_acceder_sala(user, sala):
        raise LookupError("La sala no existe o no tienes acceso.")
    mensajes = (
        MensajeChat.objects.filter(sala_id=sala.pk)
        .prefetch_related("lecturas")
        .order_by("enviado_en", "id")[:limite]
    )
    return sala, list(mensajes)


def enviar_mensaje_sala(user, sala_id=None, institucion_id=None, contenido="") -> MensajeChat:
    if sala_id is None:
        inst_id = institucion_id if user.rol == ADMIN_SISTEMA else user.institucion_id
        if not inst_id:
            raise LookupError("No se especificó una institución para la sala general.")
        sala = _asegurar_sala_general(inst_id)
    else:
        sala = _resolver_sala(user, sala_id=sala_id)

    if not sala or not usuario_puede_acceder_sala(user, sala):
        raise LookupError("La sala no existe o no tienes acceso.")
    texto = _sanitizar(contenido)
    if not texto:
        raise ValueError("El mensaje no puede estar vacío.")

    with transaction.atomic():
        if sala.tipo == SalaChat.Tipo.GENERAL:
            SalaParticipante.objects.get_or_create(institucion_id=sala.institucion_id, sala=sala, usuario_id=user.id)
        mensaje = MensajeChat.objects.create(
            institucion_id=sala.institucion_id,
            sala=sala,
            autor_id=user.id,
            contenido=texto[:2000],
            enviado_en=timezone.now(),
        )
        payload_msg = {
            "id": mensaje.pk,
            "sala": sala.pk,
            "institucion_id": sala.institucion_id,
            "autor_id": user.id,
            "contenido": mensaje.contenido,
            "enviado_en": mensaje.enviado_en.isoformat(),
        }
        _emitir_mensaje_chat(sala, payload_msg)
    return mensaje


def leido_por(mensaje: MensajeChat) -> list[int]:
    """Ids de quienes ya leyeron `mensaje` (estado de entrega, documento de
    arquitectura 3.4: "estado de entrega"). El autor no necesita marcarlo.

    Usa `.all()` (no `.values_list()`) a propósito: así reutiliza el prefetch de
    `lecturas` que hace `listar_mensajes_sala`, en vez de una consulta por mensaje
    al serializar una lista (N+1)."""
    return sorted(lectura.usuario_id for lectura in mensaje.lecturas.all())


def marcar_mensaje_leido(user, mensaje_id) -> MensajeChat:
    """Registra que `user` leyó `mensaje_id` (HU-27/HU-28). Solo la parte de base de
    datos: el aviso en vivo lo hace quien llama (ver `emitir_lectura_mensaje_sync`
    y `core/consumers.py`), para no anidar `async_to_sync` dentro de un consumer que
    ya corre en su propio loop de asyncio (ver `destinos_y_payload_lectura`).

    Lanza LookupError si el mensaje no existe o el usuario no tiene acceso a su sala.
    """
    mensaje = MensajeChat.objects.filter(pk=mensaje_id).select_related("sala").first()
    if not mensaje or not usuario_puede_acceder_sala(user, mensaje.sala):
        raise LookupError("El mensaje no existe o no tienes acceso a su sala.")
    if mensaje.autor_id != user.id:
        LecturaMensajeChat.objects.get_or_create(mensaje=mensaje, usuario_id=user.id)
    return mensaje


def _payload_lectura_mensaje(mensaje: MensajeChat, usuario_id) -> dict:
    return {"mensaje_id": mensaje.pk, "sala": mensaje.sala_id, "usuario_id": usuario_id}


def destinos_y_payload_lectura(mensaje: MensajeChat, usuario_id) -> tuple[list[str], dict]:
    """Para llamar desde un consumer async: hace la consulta síncrona necesaria
    (`_destinos_mensaje_chat`) y devuelve todo lo que necesita para emitir el evento
    con `await self.channel_layer.group_send(...)` directo, sin pasar por
    `async_to_sync`."""
    return _destinos_mensaje_chat(mensaje.sala), _payload_lectura_mensaje(mensaje, usuario_id)


def emitir_lectura_mensaje_sync(mensaje: MensajeChat, usuario_id) -> None:
    """Para llamadores síncronos (vistas REST). Un consumer async debe usar
    `destinos_y_payload_lectura` y emitir con `await` directo en vez de esto."""
    try:
        capa = get_channel_layer()
        if capa is None:
            return
        destinos, payload = destinos_y_payload_lectura(mensaje, usuario_id)
        for grupo in destinos:
            async_to_sync(capa.group_send)(grupo, {"type": "chat.leido", "evento": "chat.leido", "lectura": payload})
    except Exception:  # noqa: BLE001 - la lectura ya quedó guardada; solo falla el aviso en vivo
        logger.exception("No se pudo emitir el estado de entrega en tiempo real.")


def _destinos_mensaje_chat(sala) -> list[str]:
    """A quién avisarle en vivo: evita depender de la tabla Usuario (que no existe aquí).

    Sala GENERAL: todos los conectados de la institución (ya están en `grupo_presencia`)
    más los ADMIN_SISTEMA. Sala PRIVADA: solo sus participantes (`grupo_usuario`).
    """
    if sala.tipo == SalaChat.Tipo.GENERAL:
        return [grupo_presencia(sala.institucion_id), GRUPO_ADMIN_SISTEMA]
    participantes = SalaParticipante.objects.filter(sala=sala).values_list("usuario_id", flat=True)
    return [grupo_usuario(uid) for uid in participantes]


def _emitir_mensaje_chat(sala, payload_msg) -> None:
    try:
        capa = get_channel_layer()
        if capa is None:
            return
        for grupo in _destinos_mensaje_chat(sala):
            async_to_sync(capa.group_send)(
                grupo, {"type": "chat.mensaje", "evento": EVENTO_CHAT_MENSAJE, "mensaje": payload_msg}
            )
    except Exception:  # noqa: BLE001 - el mensaje ya quedó guardado; solo falla el aviso en vivo
        logger.exception("No se pudo emitir el mensaje de chat en tiempo real.")


# ---------------------------------------------------------------------------- Presencia (en línea)
# `presencia:{usuario_id}` -> hash {channel_name: "ACTIVO"|"AUSENTE"} con TTL 120s (una
# pestaña = un campo; se renueva con cada "ping" del cliente, se borra su campo al cerrar).
# `presencia_institucion:{institucion_id}` -> set de usuario_id con al menos una pestaña
# abierta. No depende de la tabla Usuario: es autosuficiente dentro de este microservicio.
PRESENCIA_TTL = 120


def clave_presencia_institucion(institucion_id) -> str:
    return f"presencia_institucion:{institucion_id}"


def usuarios_conectados(user, institucion_id=None):
    """(disponible, [{"id":, "es_usted":}]) — en línea en la institución pedida.

    `disponible` es False si Redis no responde: la presencia es accesoria, nunca debe
    romper el resto del chat.
    """
    import redis
    from django.conf import settings

    if user.rol != ADMIN_SISTEMA:
        institucion_id = user.institucion_id
    if not institucion_id:
        return True, []
    try:
        cliente = redis.Redis.from_url(
            settings.REDIS_URL, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
        )
        try:
            ids = cliente.smembers(clave_presencia_institucion(institucion_id))
        finally:
            cliente.close()
    except Exception:  # noqa: BLE001
        logger.warning("No se pudo consultar la presencia en Redis.", exc_info=True)
        return False, []
    conectados = [{"id": int(uid), "es_usted": int(uid) == user.id} for uid in ids]
    conectados.sort(key=lambda u: (not u["es_usted"], u["id"]))
    return True, conectados
