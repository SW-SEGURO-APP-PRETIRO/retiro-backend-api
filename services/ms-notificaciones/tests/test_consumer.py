"""Pruebas del WebSocket de notificaciones (HU-25, HU-27).

El handshake real (firma, claims, URL) se prueba en test_ws_auth.py.
Aquí el primer mensaje también es obligatorio: un reemplazo de
`_usuario_desde_token` devuelve el usuario del caso.
"""
import asyncio
import time

import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator

from core.consumers import NotificacionesConsumer
from core.services import crear_y_emitir_notificacion

pytestmark = pytest.mark.django_db(transaction=True)


class _UsuarioFalso:
    is_authenticated = True

    def __init__(self, id, rol="PADRE", institucion_id=4):
        self.id = id
        self.rol = rol
        self.institucion_id = institucion_id


async def _conectar(usuario, monkeypatch):
    async def _falso(token):
        assert token == "access-de-prueba"
        return usuario

    monkeypatch.setattr("core.consumers._usuario_desde_token", _falso)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    if conectado:
        await comunicador.send_json_to({"evento": "auth", "token": "access-de-prueba"})
        assert await comunicador.receive_json_from(timeout=1) == {"evento": "auth.ok"}
    return comunicador, conectado


@pytest.mark.asyncio
async def test_sin_mensaje_de_auth_cierra_con_4001(monkeypatch):
    monkeypatch.setattr("core.consumers.ESPERA_AUTH_S", 0.05)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = None
    conectado, _ = await comunicador.connect()
    assert conectado is True
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


async def _cierra_porque_la_url_trae_token(consulta):
    comunicador = WebsocketCommunicator(
        NotificacionesConsumer.as_asgi(), f"/ws/notificaciones/?{consulta}"
    )
    comunicador.scope["user"] = _UsuarioFalso(id=1)
    conectado, _ = await comunicador.connect()
    assert conectado is True
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


@pytest.mark.asyncio
async def test_token_en_la_url_cierra_con_4001():
    await _cierra_porque_la_url_trae_token("token=no-es-credencial")


@pytest.mark.asyncio
@pytest.mark.parametrize("consulta", ["token", "token=", "token=&a=1"])
async def test_token_vacio_en_la_url_cierra_con_4001(consulta):
    await _cierra_porque_la_url_trae_token(consulta)


@pytest.mark.asyncio
async def test_el_primer_mensaje_autentica(monkeypatch):
    async def _falso(token):
        assert token == "access-de-prueba"
        return _UsuarioFalso(id=7, institucion_id=0)

    monkeypatch.setattr("core.consumers._usuario_desde_token", _falso)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = None
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "auth", "token": "access-de-prueba"})
    assert await comunicador.receive_json_from() == {"evento": "auth.ok"}
    await comunicador.disconnect()


@pytest.mark.asyncio
async def test_si_la_validacion_tarda_mas_que_el_plazo_no_abre_sesion(monkeypatch):
    monkeypatch.setattr("core.consumers.ESPERA_AUTH_S", 0.05)

    async def _lento(token):
        await asyncio.sleep(0.2)
        return _UsuarioFalso(id=7, institucion_id=0)

    monkeypatch.setattr("core.consumers._usuario_desde_token", _lento)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = None
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "auth", "token": "access-lento"})
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


@pytest.mark.asyncio
async def test_un_primer_mensaje_que_no_es_auth_cierra_con_4001():
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = None
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "ping"})
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "primero",
    [{"evento": "ping"}, {"evento": "auth", "token": "no-vale"}],
)
async def test_tras_el_4001_un_frame_siguiente_no_autentica(monkeypatch, primero):
    entradas = []

    async def _falso(token):
        if token != "access-de-prueba":
            return None
        return _UsuarioFalso(id=7, institucion_id=0)

    async def _entrar(self, usuario, *, ya_aceptado=False):
        entradas.append(usuario.id)

    monkeypatch.setattr("core.consumers._usuario_desde_token", _falso)
    monkeypatch.setattr(NotificacionesConsumer, "_entrar", _entrar)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = None
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to(primero)
    await comunicador.send_json_to({"evento": "auth", "token": "access-de-prueba"})
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001
    assert entradas == []
    assert await comunicador.receive_nothing(timeout=0.2)


@pytest.mark.asyncio
async def test_el_socket_cierra_cuando_el_access_vence(monkeypatch):
    async def _falso(token):
        usuario = _UsuarioFalso(id=7, institucion_id=0)
        usuario.exp = time.time() + 0.05
        usuario.jti = "access-vigente"
        return usuario

    monkeypatch.setattr("core.consumers._usuario_desde_token", _falso)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "auth", "token": "access-de-prueba"})
    assert await comunicador.receive_json_from(timeout=1) == {"evento": "auth.ok"}
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


@pytest.mark.asyncio
async def test_un_jti_revocado_cierra_el_socket_abierto(monkeypatch):
    async def _falso(token):
        usuario = _UsuarioFalso(id=7, institucion_id=0)
        usuario.jti = "access-revocado"
        return usuario

    monkeypatch.setattr("core.consumers._usuario_desde_token", _falso)
    monkeypatch.setattr("core.consumers._jti_revocado", lambda jti: jti == "access-revocado")
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    conectado, _ = await comunicador.connect()
    assert conectado is True
    await comunicador.send_json_to({"evento": "auth", "token": "access-de-prueba"})
    assert await comunicador.receive_json_from(timeout=1) == {"evento": "auth.ok"}
    await comunicador.send_json_to({"evento": "ping"})
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


@pytest.mark.asyncio
async def test_un_usuario_ya_puesto_no_salta_el_primer_mensaje(monkeypatch):
    monkeypatch.setattr("core.consumers.ESPERA_AUTH_S", 0.05)
    comunicador = WebsocketCommunicator(NotificacionesConsumer.as_asgi(), "/ws/notificaciones/")
    comunicador.scope["user"] = _UsuarioFalso(id=1)
    conectado, _ = await comunicador.connect()
    assert conectado is True
    salida = await comunicador.receive_output(timeout=1)
    assert salida["type"] == "websocket.close"
    assert salida["code"] == 4001


@pytest.mark.asyncio
async def test_con_usuario_acepta_la_conexion(monkeypatch):
    comunicador, conectado = await _conectar(_UsuarioFalso(id=1), monkeypatch)
    assert conectado is True
    await comunicador.disconnect()


@pytest.mark.asyncio
async def test_recibe_notificacion_dirigida_a_su_grupo(monkeypatch):
    comunicador, _ = await _conectar(_UsuarioFalso(id=42, institucion_id=0), monkeypatch)
    try:
        await _crear_notificacion(destinatario_ids=42, institucion_id=0)
        mensaje = await comunicador.receive_json_from()
        assert mensaje["evento"] == "notificacion.nueva"
        assert mensaje["notificacion"]["titulo"] == "Retiro confirmado"
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_no_recibe_notificacion_de_otro_usuario(monkeypatch):
    comunicador, _ = await _conectar(_UsuarioFalso(id=1, institucion_id=0), monkeypatch)
    try:
        await _crear_notificacion(destinatario_ids=2, institucion_id=0)
        assert await comunicador.receive_nothing(timeout=0.2)
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_admin_sistema_recibe_broadcast_de_grupo_si_es_el_destinatario(monkeypatch):
    comunicador, _ = await _conectar(_UsuarioFalso(id=9, rol="ADMIN_SISTEMA", institucion_id=None), monkeypatch)
    try:
        await _crear_notificacion(destinatario_ids=9, institucion_id=0, grupo="rol_ADMIN_SISTEMA")
        mensaje = await comunicador.receive_json_from()
        assert mensaje["evento"] == "notificacion.nueva"
        assert mensaje["notificacion"]["titulo"] == "Retiro confirmado"
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_admin_no_recibe_la_notificacion_de_otro_admin_en_broadcast_de_grupo(monkeypatch):
    """Fix: antes, cualquier miembro del grupo sin entrada propia en el payload
    recibía igual los datos del primer destinatario (fuga entre usuarios)."""
    comunicador, _ = await _conectar(_UsuarioFalso(id=9, rol="ADMIN_SISTEMA", institucion_id=None), monkeypatch)
    try:
        await _crear_notificacion(destinatario_ids=1, institucion_id=0, grupo="rol_ADMIN_SISTEMA")
        assert await comunicador.receive_nothing(timeout=0.2)
    finally:
        await comunicador.disconnect()


@pytest.mark.asyncio
async def test_el_chat_y_la_presencia_ya_no_pasan_por_este_socket(monkeypatch):
    """Los atiende ms-chat en /ws/chat/ (#43)."""
    primero, _ = await _conectar(_UsuarioFalso(id=1), monkeypatch)
    segundo, _ = await _conectar(_UsuarioFalso(id=2), monkeypatch)
    try:
        await primero.send_json_to({"evento": "ping"})
        assert await primero.receive_json_from() == {"evento": "pong"}
        await primero.send_json_to({"evento": "chat.leer", "mensaje_id": 1})
        assert await primero.receive_json_from() == {"evento": "error", "codigo": "EVENTO_DESCONOCIDO"}
        assert await primero.receive_nothing(timeout=0.2)
    finally:
        await primero.disconnect()
        await segundo.disconnect()


@pytest.mark.asyncio
async def test_tras_desconectar_una_reconexion_autorizada_vuelve_a_recibir(monkeypatch):
    """#44 (BE-4.7): la reconexión autorizada debe quedar cubierta. Un usuario que
    se desconecta y abre un socket nuevo con un access todavía válido debe poder
    autenticarse otra vez y volver a recibir notificaciones en vivo, igual que en
    su primera conexión."""
    usuario = _UsuarioFalso(id=42, institucion_id=0)

    primero, conectado = await _conectar(usuario, monkeypatch)
    assert conectado is True
    await primero.disconnect()

    segundo, conectado = await _conectar(usuario, monkeypatch)
    try:
        assert conectado is True
        await _crear_notificacion(destinatario_ids=42, institucion_id=0)
        mensaje = await segundo.receive_json_from()
        assert mensaje["evento"] == "notificacion.nueva"
        assert mensaje["notificacion"]["titulo"] == "Retiro confirmado"
    finally:
        await segundo.disconnect()


@database_sync_to_async
def _crear_notificacion(**kwargs):
    kwargs.setdefault("tipo", "retiro.confirmado")
    kwargs.setdefault("titulo", "Retiro confirmado")
    kwargs.setdefault("mensaje", "Tu hijo fue retirado.")
    return crear_y_emitir_notificacion(**kwargs)
