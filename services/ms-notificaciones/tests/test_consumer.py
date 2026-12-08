"""Pruebas del WebSocket de notificaciones y presencia (HU-25, HU-27, HU-28).

La autenticación JWT del handshake (core/ws_auth.py) se prueba por separado: aquí se
inyecta scope["user"] directamente, como lo dejaría el middleware ya resuelto.
"""
import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator

from core.consumers import NotificacionesConsumer
from core.services import crear_y_emitir_notificacion, enviar_mensaje_sala

pytestmark = pytest.mark.django_db(transaction=True)


class _UsuarioFalso:
    is_authenticated = True

    def __init__(self, id, rol="PADRE", institucion_id=4):
        self.id = id
        self.rol = rol
        self.institucion_id = institucion_id


async def _conectar(usuario):
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = usuario
    conectado, _ = await comunicador.connect()
    return comunicador, conectado


@pytest.mark.asyncio
async def test_sin_usuario_rechaza_la_conexion():
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = None
    conectado, codigo = await comunicador.connect()
    assert conectado is False
    assert codigo == 4001


@pytest.mark.asyncio
async def test_con_usuario_acepta_la_conexion():
    comunicador, conectado = await _conectar(_UsuarioFalso(id=1))
    assert conectado is True
    await comunicador.disconnect()


@pytest.mark.asyncio
async def test_recibe_notificacion_dirigida_a_su_grupo():
    comunicador, _ = await _conectar(_UsuarioFalso(id=42, institucion_id=0))
    try:
        await _crear_notificacion(destinatario_ids=42, institucion_id=0)
        mensaje = await comunicador.receive_json_from()
        assert mensaje["evento"] == "notificacion.nueva"
        assert mensaje["notificacion"]["titulo"] == "Retiro confirmado"
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_no_recibe_notificacion_de_otro_usuario():
    comunicador, _ = await _conectar(_UsuarioFalso(id=1, institucion_id=0))
    try:
        await _crear_notificacion(destinatario_ids=2, institucion_id=0)
        assert await comunicador.receive_nothing(timeout=0.2)
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_presencia_se_avisa_a_los_demas_de_la_institucion():
    comunicador_a, _ = await _conectar(_UsuarioFalso(id=1, institucion_id=4))
    try:
        comunicador_b, _ = await _conectar(_UsuarioFalso(id=2, institucion_id=4))
        try:
            mensaje = await comunicador_a.receive_json_from()
            assert mensaje == {"evento": "presencia.cambio", "usuario_id": 2, "conectado": True}
        finally:
            await comunicador_b.disconnect()

        mensaje = await comunicador_a.receive_json_from()
        assert mensaje == {"evento": "presencia.cambio", "usuario_id": 2, "conectado": False}
    finally:
        await comunicador_a.disconnect()


@pytest.mark.asyncio
async def test_admin_sistema_recibe_broadcast_de_grupo_si_es_el_destinatario():
    comunicador, _ = await _conectar(_UsuarioFalso(id=9, rol="ADMIN_SISTEMA", institucion_id=None))
    try:
        await _crear_notificacion(destinatario_ids=9, institucion_id=0, grupo="rol_ADMIN_SISTEMA")
        mensaje = await comunicador.receive_json_from()
        assert mensaje["evento"] == "notificacion.nueva"
        assert mensaje["notificacion"]["titulo"] == "Retiro confirmado"
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_admin_no_recibe_la_notificacion_de_otro_admin_en_broadcast_de_grupo():
    """Fix: antes, cualquier miembro del grupo sin entrada propia en el payload
    recibía igual los datos del primer destinatario (fuga entre usuarios)."""
    comunicador, _ = await _conectar(_UsuarioFalso(id=9, rol="ADMIN_SISTEMA", institucion_id=None))
    try:
        await _crear_notificacion(destinatario_ids=1, institucion_id=0, grupo="rol_ADMIN_SISTEMA")
        assert await comunicador.receive_nothing(timeout=0.2)
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_mensaje_de_sala_general_llega_a_los_demas_de_la_institucion():
    comunicador, _ = await _conectar(_UsuarioFalso(id=1, institucion_id=4))
    try:
        await _enviar_mensaje(_UsuarioFalso(id=2, institucion_id=4), institucion_id=4, contenido="Hola")
        mensaje = await comunicador.receive_json_from()
        assert mensaje["evento"] == "chat.mensaje"
        assert mensaje["mensaje"]["autor_id"] == 2
        assert mensaje["mensaje"]["contenido"] == "Hola"
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_mensaje_de_sala_general_no_llega_a_otra_institucion():
    comunicador, _ = await _conectar(_UsuarioFalso(id=1, institucion_id=7))
    try:
        await _enviar_mensaje(_UsuarioFalso(id=2, institucion_id=4), institucion_id=4, contenido="Hola")
        assert await comunicador.receive_nothing(timeout=0.2)
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_chat_leer_avisa_el_estado_de_entrega_a_la_sala():
    """Estado de entrega (documento de arquitectura 3.4): marcar "chat.leer" por
    WebSocket avisa en vivo a los demás de la sala."""
    comunicador_a, _ = await _conectar(_UsuarioFalso(id=1, institucion_id=4))
    try:
        mensaje = await _enviar_mensaje(_UsuarioFalso(id=1, institucion_id=4), institucion_id=4, contenido="Hola")
        eco = await comunicador_a.receive_json_from()
        assert eco["evento"] == "chat.mensaje"

        comunicador_b, _ = await _conectar(_UsuarioFalso(id=2, institucion_id=4))
        try:
            presencia = await comunicador_a.receive_json_from()
            assert presencia["evento"] == "presencia.cambio"

            await comunicador_b.send_json_to({"evento": "chat.leer", "mensaje_id": mensaje.pk})
            recibido = await comunicador_a.receive_json_from()
            assert recibido["evento"] == "chat.leido"
            assert recibido["lectura"] == {"mensaje_id": mensaje.pk, "sala": mensaje.sala_id, "usuario_id": 2}
        finally:
            await comunicador_b.disconnect()
    finally:
        await comunicador_a.disconnect()


@database_sync_to_async
def _crear_notificacion(**kwargs):
    kwargs.setdefault("tipo", "retiro.confirmado")
    kwargs.setdefault("titulo", "Retiro confirmado")
    kwargs.setdefault("mensaje", "Tu hijo fue retirado.")
    return crear_y_emitir_notificacion(**kwargs)


@database_sync_to_async
def _enviar_mensaje(usuario, **kwargs):
    return enviar_mensaje_sala(usuario, **kwargs)
