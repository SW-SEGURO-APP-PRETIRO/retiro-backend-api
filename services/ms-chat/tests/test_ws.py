"""WebSocket: autenticación en el primer mensaje, roles, aislamiento, mensajes y presencia."""
import asyncio
import time

import pytest
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator

from chat import consumers
from chat.models import MensajeChat
from chat.permisos import Persona
from chat.salas import abrir_privada, sala_general
from config.asgi import application
from tests.conftest import access, access_admin_sistema, cliente

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


async def abrir(ruta="/ws/chat/"):
    socket = WebsocketCommunicator(application, ruta)
    assert (await socket.connect())[0] is True
    return socket


async def entrar(usuario_id=1, institucion_id=4, **extra):
    socket = await abrir()
    await socket.send_json_to({"evento": "auth", "token": access(usuario_id, institucion_id, **extra)})
    assert await socket.receive_json_from() == {"evento": "auth.ok"}
    return socket


async def cierra_con(socket, codigo):
    salida = await socket.receive_output()
    assert (salida["type"], salida.get("code")) == ("websocket.close", codigo)


async def recibir(socket, evento):
    """El siguiente aviso de ese tipo; los de presencia llegan intercalados."""
    while True:
        datos = await socket.receive_json_from()
        if datos["evento"] == evento:
            return datos


async def nada_de(socket, evento):
    while not await socket.receive_nothing(timeout=0.2):
        assert (await socket.receive_json_from())["evento"] != evento


general = database_sync_to_async(lambda plantel=4: sala_general(Persona(1, plantel)).pk)
privada = database_sync_to_async(lambda: abrir_privada(Persona(1, 4), 2)[0].pk)


@pytest.mark.parametrize("consulta", ["token=x", "token", "token=", "a=1&token=", "%74oken=x"])
async def test_token_en_la_url_cierra_4001(consulta):
    await cierra_con(await abrir(f"/ws/chat/?{consulta}"), 4001)


async def test_sin_primer_mensaje_cierra_4001_al_vencer_el_plazo(monkeypatch):
    assert consumers.ESPERA_WSS_SEGUNDOS == 5
    monkeypatch.setattr(consumers, "ESPERA_WSS_SEGUNDOS", 0.05)
    await cierra_con(await abrir(), 4001)


async def test_el_plazo_incluye_la_validacion(monkeypatch):
    monkeypatch.setattr(consumers, "ESPERA_WSS_SEGUNDOS", 0.05)
    validar = consumers.usuario_desde_access
    monkeypatch.setattr(consumers, "usuario_desde_access", lambda token: time.sleep(0.2) or validar(token))
    socket = await abrir()
    await socket.send_json_to({"evento": "auth", "token": access()})
    await cierra_con(socket, 4001)
    assert await socket.receive_nothing(timeout=0.4)


@pytest.mark.parametrize(
    "primero",
    [
        "no es json",
        "[]",
        '{"evento": "ping"}',
        '{"evento": "auth"}',
        '{"evento": "auth", "token": 5}',
        '{"evento": "auth", "token": "x.y.z"}',
    ],
)
async def test_primer_mensaje_no_valido_cierra_4001_y_es_definitivo(primero):
    socket = await abrir()
    await socket.send_to(text_data=primero)
    await socket.send_json_to({"evento": "auth", "token": access()})
    await cierra_con(socket, 4001)
    assert await socket.receive_nothing(timeout=0.2)


async def test_refresh_y_access_revocado_cierran_4001(redis_falso):
    redis_falso.claves.add("jti_revocado:cortado")
    for token in (access(token_type="refresh"), access(jti="cortado")):
        socket = await abrir()
        await socket.send_json_to({"evento": "auth", "token": token})
        await cierra_con(socket, 4001)


async def test_sin_redis_no_se_abre_sesion(redis_falso):
    redis_falso.caido = True
    socket = await abrir()
    await socket.send_json_to({"evento": "auth", "token": access()})
    await cierra_con(socket, 4001)


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "GUARDIA", "CUIDADOR_FIJO"])
async def test_un_rol_sin_chat_cierra_4003_sin_auth_ok(rol):
    token = access_admin_sistema() if rol == "ADMIN_SISTEMA" else access(rol=rol)
    socket = await abrir()
    await socket.send_json_to({"evento": "auth", "token": token})
    await cierra_con(socket, 4003)


async def test_el_socket_cierra_al_vencer_el_access():
    ahora = int(time.time())
    socket = await entrar(iat=ahora - 898, exp=ahora + 2)
    while (salida := await socket.receive_output(timeout=4))["type"] != "websocket.close":
        pass
    assert salida["code"] == 4001


async def test_revocar_corta_en_el_siguiente_mensaje_y_en_el_siguiente_aviso(redis_falso):
    sala = await general()
    escribe, escucha = await entrar(1, jti="uno"), await entrar(2, jti="dos")
    await escribe.send_json_to({"evento": "ping"})
    await recibir(escribe, "pong")
    redis_falso.claves.add("jti_revocado:dos")
    await escribe.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "Hola"})
    while (salida := await escucha.receive_output())["type"] != "websocket.close":
        assert "chat.mensaje" not in salida["text"]
    assert salida["code"] == 4001
    redis_falso.claves.add("jti_revocado:uno")
    await escribe.send_json_to({"evento": "ping"})
    while (salida := await escribe.receive_output())["type"] != "websocket.close":
        assert "pong" not in salida["text"]
    assert salida["code"] == 4001


async def test_mensaje_de_la_general_llega_solo_al_plantel():
    sala = await general()
    ana, luis, ajeno = await entrar(1), await entrar(2), await entrar(9, 7)
    await ana.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "<b>Hola</b>"})
    for socket in (ana, luis):
        mensaje = (await recibir(socket, "chat.mensaje"))["mensaje"]
        assert (mensaje["autor_id"], mensaje["contenido"], mensaje["sala"]) == (1, "Hola", sala)
    await nada_de(ajeno, "chat.mensaje")
    for socket in (ana, luis, ajeno):
        await socket.disconnect()


async def test_mensaje_privado_llega_solo_a_los_dos():
    sala = await privada()
    ana, luis, tercero = await entrar(1), await entrar(2), await entrar(3)
    await ana.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "Hola"})
    assert (await recibir(luis, "chat.mensaje"))["mensaje"]["sala"] == sala
    await nada_de(tercero, "chat.mensaje")
    await tercero.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "x"})
    assert (await recibir(tercero, "error"))["codigo"] == "SALA_NO_ENCONTRADA"
    for socket in (ana, luis, tercero):
        await socket.disconnect()


async def test_lo_enviado_por_rest_llega_en_vivo():
    luis = await entrar(2)
    api = cliente(access(1))
    enviar = database_sync_to_async(
        lambda: api.post("/api/v1/chat/salas/general/", {"contenido": "Hola"}, format="json").status_code
    )
    assert await enviar() == 201
    assert (await recibir(luis, "chat.mensaje"))["mensaje"]["contenido"] == "Hola"
    await luis.disconnect()


async def test_lectura_se_avisa_una_sola_vez():
    sala = await general()
    ana, luis = await entrar(1), await entrar(2)
    await ana.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "Hola"})
    mensaje = (await recibir(luis, "chat.mensaje"))["mensaje"]["id"]
    await luis.send_json_to({"evento": "chat.leer", "mensaje_id": mensaje})
    aviso = await recibir(ana, "chat.leido")
    assert aviso["lectura"] == {"mensaje_id": mensaje, "sala": sala, "usuario_id": 2}
    await luis.send_json_to({"evento": "chat.leer", "mensaje_id": mensaje})
    await nada_de(ana, "chat.leido")
    await ana.disconnect()
    await luis.disconnect()


@pytest.mark.parametrize(
    "texto, codigo",
    [
        ("{", "MENSAJE_INVALIDO"),
        ("[]", "MENSAJE_INVALIDO"),
        ('{"evento": ["x"]}', "EVENTO_DESCONOCIDO"),
        ('{"evento": "chat.enviar", "sala_id": true, "contenido": "x"}', "MENSAJE_INVALIDO"),
        ('{"evento": "chat.enviar", "sala_id": 1, "contenido": 5}', "MENSAJE_INVALIDO"),
        ('{"evento": "chat.enviar", "sala_id": 99999, "contenido": "x"}', "SALA_NO_ENCONTRADA"),
        ('{"evento": "chat.leer", "mensaje_id": 99999}', "MENSAJE_NO_ENCONTRADO"),
    ],
)
async def test_un_evento_no_valido_responde_error_y_no_corta(texto, codigo):
    socket = await entrar()
    await socket.send_to(text_data=texto)
    assert (await recibir(socket, "error"))["codigo"] == codigo
    await socket.send_json_to({"evento": "ping"})
    await recibir(socket, "pong")
    await socket.disconnect()


async def test_un_mensaje_demasiado_grande_cierra_1009():
    socket = await entrar()
    await socket.send_to(text_data="x" * (consumers.MAX_CARACTERES + 1))
    while (salida := await socket.receive_output())["type"] != "websocket.close":
        pass
    assert salida["code"] == 1009
    assert not await database_sync_to_async(MensajeChat.objects.exists)()


async def test_presencia_avisa_solo_la_primera_y_la_ultima_pestana(redis_falso):
    luis = await entrar(2)
    await recibir(luis, "presencia.cambio")  # la propia
    primera = await entrar(1)
    assert await recibir(luis, "presencia.cambio") == {
        "evento": "presencia.cambio", "usuario_id": 1, "conectado": True,
    }
    segunda = await entrar(1)
    await asyncio.sleep(0.05)
    await segunda.disconnect()
    await nada_de(luis, "presencia.cambio")
    await primera.disconnect()
    assert (await recibir(luis, "presencia.cambio"))["conectado"] is False
    await luis.disconnect()
    assert redis_falso.ordenados["chat_presencia:4"] == {}


async def test_sin_presencia_el_chat_sigue(monkeypatch):
    def caido():
        raise ConnectionError("Redis caído")

    monkeypatch.setattr(consumers.presencia, "cliente_async", caido)
    sala = await general()
    socket = await entrar()
    await socket.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "Hola"})
    await recibir(socket, "chat.mensaje")
    await socket.disconnect()


async def test_al_reconectar_se_recupera_por_rest_lo_que_llego_mientras_tanto():
    sala = await general()
    token = access(2)
    primero = await abrir()
    await primero.send_json_to({"evento": "auth", "token": token})
    assert await primero.receive_json_from() == {"evento": "auth.ok"}
    await primero.disconnect()

    ana = await entrar(1)
    await ana.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "Sin conexión"})
    await recibir(ana, "chat.mensaje")

    # El mismo access sirve mientras no venza. Lo perdido no se repite por el socket: se pide por REST.
    segundo = await abrir()
    await segundo.send_json_to({"evento": "auth", "token": token})
    assert await segundo.receive_json_from() == {"evento": "auth.ok"}
    await nada_de(segundo, "chat.mensaje")
    pagina = await database_sync_to_async(lambda: cliente(token).get(f"/api/v1/chat/salas/{sala}/mensajes/").data)()
    assert [m["contenido"] for m in pagina["mensajes"]] == ["Sin conexión"]

    await ana.send_json_to({"evento": "chat.enviar", "sala_id": sala, "contenido": "De vuelta"})
    assert (await recibir(segundo, "chat.mensaje"))["mensaje"]["contenido"] == "De vuelta"
    await ana.disconnect()
    await segundo.disconnect()


async def test_no_se_reconecta_con_un_access_revocado(redis_falso):
    socket = await entrar(1, jti="cortado")
    await socket.disconnect()
    redis_falso.claves.add("jti_revocado:cortado")
    otro = await abrir()
    await otro.send_json_to({"evento": "auth", "token": access(1, jti="cortado")})
    await cierra_con(otro, 4001)


async def test_no_se_reconecta_con_un_access_vencido():
    socket = await entrar(1)
    await socket.disconnect()
    ahora = int(time.time())
    otro = await abrir()
    await otro.send_json_to({"evento": "auth", "token": access(1, iat=ahora - 901, exp=ahora - 1)})
    await cierra_con(otro, 4001)
