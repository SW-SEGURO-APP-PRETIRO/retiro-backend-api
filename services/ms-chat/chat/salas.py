"""Reglas de salas y mensajes. Solo base de datos: el aviso en vivo lo envía `chat.vivo`.

Toda consulta filtra por el plantel de la persona. Una sala ajena y una inexistente dan el mismo error.
"""
from django.db import transaction
from django.db.models import Max, Q
from django.utils.html import strip_tags

from chat.identidades import usa_el_chat_en
from chat.models import LecturaMensajeChat, MensajeChat, SalaChat, SalaParticipante
from chat.permisos import Persona

MAX_CONTENIDO = 2000
MENSAJES_POR_PAGINA = 50


class NoEncontrado(Exception):
    """No existe o no es visible para quien pregunta."""


class DatoInvalido(Exception):
    """El valor no se puede aceptar."""


def sanitizar(texto: str) -> str:
    """Quita las etiquetas HTML (RS-23). Los clientes igual deben mostrarlo como texto."""
    return strip_tags(texto).strip()


def sala_general(persona: Persona) -> SalaChat:
    sala, _ = SalaChat.objects.get_or_create(
        institucion_id=persona.institucion_id,
        tipo=SalaChat.Tipo.GENERAL,
        pareja="",
        defaults={"nombre": "Sala general"},
    )
    return sala


def _visibles(persona: Persona):
    propias = SalaParticipante.objects.filter(
        institucion_id=persona.institucion_id, usuario_id=persona.usuario_id
    ).values("sala_id")
    return SalaChat.objects.filter(institucion_id=persona.institucion_id).filter(
        Q(tipo=SalaChat.Tipo.GENERAL) | Q(pk__in=propias)
    )


def listar_salas(persona: Persona) -> list[SalaChat]:
    """La general y las conversaciones privadas de la persona, cada una con su último mensaje."""
    sala_general(persona)
    salas = list(_visibles(persona).annotate(ultimo_id=Max("mensajes__id")).order_by("tipo", "id"))
    ultimos = MensajeChat.objects.in_bulk([sala.ultimo_id for sala in salas if sala.ultimo_id])
    for sala in salas:
        sala.ultimo_mensaje = ultimos.get(sala.ultimo_id)
    return salas


def buscar_sala(persona: Persona, sala_id: int) -> SalaChat:
    sala = _visibles(persona).filter(pk=sala_id).first()
    if sala is None:
        raise NoEncontrado("La sala no existe o no tiene acceso.")
    return sala


def abrir_privada(persona: Persona, destinatario_id: int, nombre: str = "") -> tuple[SalaChat, bool]:
    """La conversación entre las dos cuentas y si se acaba de crear."""
    if destinatario_id == persona.usuario_id:
        raise DatoInvalido("No puede iniciar una conversación con usted mismo.")
    # Fuera de la transacción: es una llamada de red.
    if not usa_el_chat_en(destinatario_id, persona.institucion_id):
        raise NoEncontrado("El destinatario no existe en su institución o no usa el chat.")
    cuentas = sorted((persona.usuario_id, destinatario_id))
    with transaction.atomic():
        sala, creada = SalaChat.objects.get_or_create(
            institucion_id=persona.institucion_id,
            tipo=SalaChat.Tipo.PRIVADA,
            pareja=f"{cuentas[0]}-{cuentas[1]}",
            defaults={"nombre": sanitizar(nombre)[:100]},
        )
        if creada:
            SalaParticipante.objects.bulk_create(
                SalaParticipante(institucion_id=persona.institucion_id, sala=sala, usuario_id=cuenta)
                for cuenta in cuentas
            )
    return sala, creada


def participantes(sala: SalaChat) -> list[int]:
    return list(sala.participantes.order_by("usuario_id").values_list("usuario_id", flat=True))


def contactos(persona: Persona) -> list[int]:
    """Cuentas con las que la persona tiene una conversación privada."""
    privadas = _visibles(persona).filter(tipo=SalaChat.Tipo.PRIVADA)
    return list(
        SalaParticipante.objects.filter(sala__in=privadas)
        .exclude(usuario_id=persona.usuario_id)
        .order_by("usuario_id")
        .values_list("usuario_id", flat=True)
        .distinct()
    )


def listar_mensajes(sala: SalaChat, antes_de: int | None = None) -> tuple[list[MensajeChat], bool]:
    """Los más recientes, del más antiguo al más nuevo, y si quedan anteriores."""
    consulta = MensajeChat.objects.filter(sala=sala)
    if antes_de is not None:
        consulta = consulta.filter(pk__lt=antes_de)
    pagina = list(consulta.prefetch_related("lecturas").order_by("-id")[: MENSAJES_POR_PAGINA + 1])
    hay_mas = len(pagina) > MENSAJES_POR_PAGINA
    return pagina[:MENSAJES_POR_PAGINA][::-1], hay_mas


def enviar_mensaje(persona: Persona, sala: SalaChat, contenido: str) -> MensajeChat:
    texto = sanitizar(contenido)
    if not texto:
        raise DatoInvalido("El mensaje no puede estar vacío.")
    if len(texto) > MAX_CONTENIDO:
        raise DatoInvalido(f"El mensaje no puede pasar de {MAX_CONTENIDO} caracteres.")
    with transaction.atomic():
        # En la general, participa quien escribe. Leerla no exige una fila.
        SalaParticipante.objects.get_or_create(
            sala=sala, usuario_id=persona.usuario_id, defaults={"institucion_id": sala.institucion_id}
        )
        return MensajeChat.objects.create(
            institucion_id=sala.institucion_id, sala=sala, autor_id=persona.usuario_id, contenido=texto
        )


def marcar_leido(persona: Persona, mensaje_id: int) -> tuple[MensajeChat, bool]:
    """El mensaje y si la lectura es nueva."""
    mensaje = (
        MensajeChat.objects.select_related("sala").filter(pk=mensaje_id, sala__in=_visibles(persona)).first()
    )
    if mensaje is None:
        raise NoEncontrado("El mensaje no existe o no tiene acceso.")
    if mensaje.autor_id == persona.usuario_id:
        return mensaje, False
    _, nueva = LecturaMensajeChat.objects.get_or_create(mensaje=mensaje, usuario_id=persona.usuario_id)
    return mensaje, nueva


def leido_por(mensaje: MensajeChat) -> list[int]:
    # `.all()` reutiliza el prefetch de listar_mensajes.
    return sorted(lectura.usuario_id for lectura in mensaje.lecturas.all())
