"""Chat de salas (general y privada) y presencia por institución — requisito aparte,
del bimestre de Aplicaciones Web Avanzadas, ya implementado en el monolito y portado
aquí sin nombres/roles de usuario: ms-notificaciones no tiene acceso a esa tabla
(vive en ms-auth/ms-cuentas), así que todo trabaja con ids (ver core/services.py)."""
import pytest

from core.models import SalaChat
from core.services import (
    crear_o_obtener_sala_privada,
    enviar_mensaje_sala,
    listar_contactos_chat,
    listar_mensajes_sala,
    listar_salas_de,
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


def test_admin_sistema_sin_institucion_no_crea_salas_al_listar():
    assert listar_salas_de(_U(9, rol="ADMIN_SISTEMA", institucion_id=None)) == []


def test_admin_sistema_puede_pedir_la_general_de_una_institucion():
    salas = listar_salas_de(_U(9, rol="ADMIN_SISTEMA", institucion_id=None), institucion_id=4)
    assert len(salas) == 1 and salas[0].institucion_id == 4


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

