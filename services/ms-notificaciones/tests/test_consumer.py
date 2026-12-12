"""Pruebas del WebSocket de notificaciones y presencia (HU-25, HU-27, HU-28).

La autenticación se simula en la frontera de validación JWT, y cada conexión usa el
protocolo real de primer mensaje antes de recibir notificaciones o presencia.
"""
import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator

from core import consumers
from core.consumers import NotificacionesConsumer
from core.services import crear_y_emitir_notificacion, enviar_mensaje_sala

pytestmark = pytest.mark.django_db(transaction=True)
_USUARIOS_POR_TOKEN = {}


class _UsuarioFalso:
    is_authenticated = True

    def __init__(self, id, rol="PADRE", institucion_id=4):
        self.id = id
        self.rol = rol
        self.institucion_id = institucion_id


@pytest.fixture(autouse=True)
def simular_validacion_jwt(monkeypatch):
    _USUARIOS_POR_TOKEN.clear()

    async def autenticar(token):
        return _USUARIOS_POR_TOKEN.get(token)

    monkeypatch.setattr(consumers, "_usuario_desde_token", autenticar)
    yield
    _USUARIOS_POR_TOKEN.clear()


async def _conectar(usuario):
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    token = f"token-{id(usuario)}"
    _USUARIOS_POR_TOKEN[token] = usuario
    await comunicador.send_json_to({"evento": "auth", "access_token": token})
    assert await comunicador.receive_json_from() == {"evento": "auth.ok"}
    return comunicador, conectado


@pytest.mark.asyncio
async def test_autenticacion_debe_ser_el_primer_mensaje():
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "ping"})
    cierre = await comunicador.receive_output()
    assert cierre == {"type": "websocket.close", "code": 4001}


@pytest.mark.asyncio
async def test_json_invalido_antes_de_autenticarse_cierra_la_conexion():
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_to(text_data="{")
    cierre = await comunicador.receive_output()
    assert cierre == {"type": "websocket.close", "code": 4001}


@pytest.mark.asyncio
async def test_token_en_query_string_no_autentica():
    comunicador = WebsocketCommunicator(
        NotificacionesConsumer.as_asgi(),
        "/ws/notificaciones/?token=token-valido",
    )
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "ping"})
    cierre = await comunicador.receive_output()
    assert cierre == {"type": "websocket.close", "code": 4001}


@pytest.mark.asyncio
async def test_cierra_si_no_se_autentica_en_el_plazo(monkeypatch):
    monkeypatch.setattr(consumers, "AUTH_TIMEOUT_SECONDS", 0)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    assert conectado is True
    cierre = await comunicador.receive_output()
    assert cierre == {"type": "websocket.close", "code": 4001}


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
async def test_admin_sistema_no_recibe_chat_ni_presencia_escolar():
    comunicador, _ = await _conectar(_UsuarioFalso(id=9, rol="ADMIN_SISTEMA", institucion_id=None))
    try:
        comunicador_escolar, _ = await _conectar(_UsuarioFalso(id=2, rol="PADRE", institucion_id=4))
        try:
            await _enviar_mensaje(_UsuarioFalso(id=2, institucion_id=4), institucion_id=4, contenido="Hola colegio")
            assert await comunicador.receive_nothing(timeout=0.2)
        finally:
            await comunicador_escolar.disconnect()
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
