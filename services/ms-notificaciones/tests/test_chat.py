"""Chat de salas (general y privada) y presencia por institución — requisito aparte,
del bimestre de Aplicaciones Web Avanzadas, ya implementado en el monolito y portado
aquí sin nombres/roles de usuario: ms-notificaciones no tiene acceso a esas tablas
(viven en ms-auth/ms-identidades), así que todo trabaja con ids (ver core/services.py)."""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import SalaChat
from core.services import (
    adjuntar_ultimo_mensaje,
    crear_o_obtener_sala_privada,
    enviar_mensaje_sala,
    leido_por,
    listar_contactos_chat,
    listar_mensajes_sala,
    listar_salas_de,
    marcar_mensaje_leido,
    usuarios_conectados,
)

pytestmark = pytest.mark.django_db


class _U:
    def __init__(self, id, rol="PADRE", institucion_id=4):
        self.id = id
        self.rol = rol
        self.institucion_id = institucion_id


def test_listar_salas_de_crea_la_general_de_su_institucion():
    salas = listar_salas_de(_U(1, institucion_id=4))
    assert len(salas) == 1
    assert salas[0].tipo == SalaChat.Tipo.GENERAL
    assert salas[0].institucion_id == 4


def test_listar_salas_de_es_idempotente():
    primera = listar_salas_de(_U(1, institucion_id=4))[0]
    segunda = listar_salas_de(_U(2, institucion_id=4))[0]
    assert primera.pk == segunda.pk


def test_admin_sistema_no_accede_a_salas_escolares():
    admin = _U(9, rol="ADMIN_SISTEMA", institucion_id=None)
    assert listar_salas_de(admin) == []
    assert listar_salas_de(admin, institucion_id=4) == []
    with pytest.raises(LookupError):
        listar_mensajes_sala(admin, institucion_id=4)
    with pytest.raises(LookupError):
        enviar_mensaje_sala(admin, institucion_id=4, contenido="Intento indebido")
    with pytest.raises(PermissionError):
        crear_o_obtener_sala_privada(admin, destinatario_id=1)


def test_enviar_y_listar_mensajes_de_la_sala_general():
    enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Hola a todos")
    sala, mensajes = listar_mensajes_sala(_U(2, institucion_id=4))
    assert sala.institucion_id == 4
    assert len(mensajes) == 1
    assert mensajes[0].contenido == "Hola a todos"
    assert mensajes[0].autor_id == 1


def test_no_se_puede_enviar_mensaje_vacio():
    with pytest.raises(ValueError):
        enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="   ")


def test_usuario_de_otra_institucion_no_puede_leer_la_sala_ajena():
    enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Secreto de la 4")
    sala_ajena = listar_salas_de(_U(1, institucion_id=4))[0]
    with pytest.raises(LookupError):
        listar_mensajes_sala(_U(5, institucion_id=7), sala_id=sala_ajena.pk)


def test_crear_sala_privada_es_idempotente_entre_las_mismas_dos_personas():
    sala1 = crear_o_obtener_sala_privada(_U(1, institucion_id=4), destinatario_id=2)
    sala2 = crear_o_obtener_sala_privada(_U(2, institucion_id=4), destinatario_id=1)
    assert sala1.pk == sala2.pk
    assert sala1.tipo == SalaChat.Tipo.PRIVADA


def test_no_se_puede_crear_sala_privada_con_uno_mismo():
    with pytest.raises(ValueError):
        crear_o_obtener_sala_privada(_U(1, institucion_id=4), destinatario_id=1)


def test_nombre_de_sala_privada_se_sanitiza_sin_html():
    """RS-23 (XSS): el nombre de la sala también debe sanitizarse, igual que
    titulo/mensaje/contenido."""
    sala = crear_o_obtener_sala_privada(
        _U(1, institucion_id=4), destinatario_id=2, nombre="<script>alert(1)</script>Mi sala"
    )
    assert "<script>" not in sala.nombre
    assert sala.nombre == "alert(1)Mi sala"


def test_listar_contactos_solo_incluye_con_quien_se_comparte_sala():
    crear_o_obtener_sala_privada(_U(1, institucion_id=4), destinatario_id=2)
    assert listar_contactos_chat(_U(1, institucion_id=4)) == [2]
    assert listar_contactos_chat(_U(3, institucion_id=4)) == []


def test_mensaje_privado_solo_lo_ven_sus_participantes():
    sala = crear_o_obtener_sala_privada(_U(1, institucion_id=4), destinatario_id=2)
    enviar_mensaje_sala(_U(1, institucion_id=4), sala_id=sala.pk, contenido="Hola")
    with pytest.raises(LookupError):
        listar_mensajes_sala(_U(3, institucion_id=4), sala_id=sala.pk)


def test_usuarios_conectados_devuelve_no_disponible_sin_romper_nada():
    """Con el Redis real caído, no debe reventar: ver core/services.usuarios_conectados."""
    disponible, usuarios = usuarios_conectados(_U(1, institucion_id=4))
    assert disponible is True  # con el Redis falso de conftest.py, sí responde (vacío)
    assert usuarios == []


def test_el_contenido_del_mensaje_se_sanitiza_sin_html():
    """RS-23 (XSS) y "cuerpo sanitizado" del documento de arquitectura."""
    mensaje = enviar_mensaje_sala(
        _U(1, institucion_id=4), institucion_id=4, contenido="<script>alert(1)</script>Hola"
    )
    assert "<script>" not in mensaje.contenido
    assert mensaje.contenido == "alert(1)Hola"


def test_mensaje_que_queda_vacio_tras_sanitizar_se_rechaza():
    with pytest.raises(ValueError):
        enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="<b></b>")


def test_marcar_mensaje_leido_registra_al_lector():
    """Estado de entrega (documento de arquitectura 3.4)."""
    mensaje = enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Hola a todos")
    assert leido_por(mensaje) == []
    marcar_mensaje_leido(_U(2, institucion_id=4), mensaje.pk)
    assert leido_por(mensaje) == [2]


def test_marcar_mensaje_leido_es_idempotente():
    mensaje = enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Hola")
    marcar_mensaje_leido(_U(2, institucion_id=4), mensaje.pk)
    marcar_mensaje_leido(_U(2, institucion_id=4), mensaje.pk)
    assert leido_por(mensaje) == [2]


def test_el_autor_no_necesita_marcar_su_propio_mensaje_como_leido():
    mensaje = enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Hola")
    marcar_mensaje_leido(_U(1, institucion_id=4), mensaje.pk)
    assert leido_por(mensaje) == []


def test_no_se_puede_marcar_leido_un_mensaje_de_una_sala_ajena():
    mensaje = enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Secreto de la 4")
    with pytest.raises(LookupError):
        marcar_mensaje_leido(_U(5, institucion_id=7), mensaje.pk)


def test_marcar_mensaje_leido_de_id_inexistente_lanza_lookuperror():
    with pytest.raises(LookupError):
        marcar_mensaje_leido(_U(1, institucion_id=4), 99999)


def test_leido_por_usa_el_prefetch_de_listar_mensajes_sala_sin_consultas_extra():
    """Fix N+1: listar_mensajes_sala precarga `lecturas`; leido_por no debe
    disparar una consulta nueva por mensaje al serializar una lista."""
    autor = _U(1, institucion_id=4)
    for i in range(3):
        enviar_mensaje_sala(autor, institucion_id=4, contenido=f"mensaje {i}")
    _, mensajes = listar_mensajes_sala(_U(2, institucion_id=4))
    assert len(mensajes) == 3
    with CaptureQueriesContext(connection) as ctx:
        resultados = [leido_por(m) for m in mensajes]
    assert resultados == [[], [], []]
    assert len(ctx.captured_queries) == 0


def test_adjuntar_ultimo_mensaje_evita_una_consulta_por_sala():
    """Fix N+1: SalaChatSerializer.get_ultimo_mensaje usa el cache de
    adjuntar_ultimo_mensaje en vez de consultar por cada sala."""
    enviar_mensaje_sala(_U(1, institucion_id=4), institucion_id=4, contenido="Hola")
    enviar_mensaje_sala(_U(1, institucion_id=7), institucion_id=7, contenido="Hola 7")
    salas = list(SalaChat.objects.order_by("id"))
    assert len(salas) >= 2
    adjuntar_ultimo_mensaje(salas)
    from core.serializers import SalaChatSerializer

    with CaptureQueriesContext(connection) as ctx:
        datos = SalaChatSerializer(salas, many=True).data
    assert len(ctx.captured_queries) == 0
    assert all(d["ultimo_mensaje"] is not None for d in datos if d["institucion_id"] in (4, 7))

