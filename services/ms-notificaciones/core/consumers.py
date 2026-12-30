"""Consumer WebSocket de notificaciones y alertas (HU-25, HU-27).

El chat y la presencia tienen su propio socket en ms-chat: `/ws/chat/` (#43).
"""
import asyncio
import json
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from core.services import (
    ADMIN_SISTEMA,
    GRUPO_ADMIN_SISTEMA,
    grupo_admin_escolar,
    grupo_usuario,
    marcar_leida,
)
from core.ws_auth import _jti_revocado, _usuario_desde_token, consulta_trae_token
from shared.jwt_plazos import ESPERA_WSS_SEGUNDOS

CODIGO_NO_AUTENTICADO = 4001
ESPERA_AUTH_S = ESPERA_WSS_SEGUNDOS
MAX_BYTES_MENSAJE = 4096


def _url_trae_token(scope) -> bool:
    """True si la URL trae la clave `token`. El valor no se lee: no es credencial."""
    if scope.get("token_en_url"):
        return True
    consulta = (scope.get("query_string") or b"").decode("utf-8", "replace")
    return consulta_trae_token(consulta)


class NotificacionesConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self._autenticado = False
        self._plazo_vencido = False
        self._espera_auth = None
        self.usuario = None
        if _url_trae_token(self.scope):
            # El navegador solo enseña el código si el handshake ya se aceptó.
            # Cerrar antes de accept() le llega como 1006.
            await self.accept()
            await self.close(code=CODIGO_NO_AUTENTICADO)
            return

        # Nadie entra por traer ya un usuario en el scope. El middleware lo borra
        # y, si no estuviera, el primer mensaje sigue siendo la única credencial.
        await self.accept()
        self._espera_auth = asyncio.create_task(self._vencer_auth())

    async def _vencer_auth(self):
        try:
            await asyncio.sleep(ESPERA_AUTH_S)
        except asyncio.CancelledError:
            return
        if self._autenticado:
            return
        self._plazo_vencido = True
        await self.close(code=CODIGO_NO_AUTENTICADO)

    async def _entrar(self, usuario, *, ya_aceptado=False):
        self.usuario = usuario
        self._autenticado = True
        self.grupos = [grupo_usuario(self.usuario.id)]
        if self.usuario.rol == ADMIN_SISTEMA:
            self.grupos.append(GRUPO_ADMIN_SISTEMA)
        elif self.usuario.rol == "ADMIN_ESCOLAR" and self.usuario.institucion_id:
            self.grupos.append(grupo_admin_escolar(self.usuario.institucion_id))

        # auth.ok (o accept) sale antes de unirse a los grupos: un evento del
        # canal no puede adelantarse al mensaje que declara la sesión abierta.
        if not ya_aceptado:
            await self.accept()
        if ya_aceptado:
            await self.send_json({"evento": "auth.ok"})

        for grupo in self.grupos:
            await self.channel_layer.group_add(grupo, self.channel_name)
        exp = getattr(self.usuario, "exp", None)
        self._cierre_por_exp = (
            asyncio.create_task(self._cerrar_cuando_vence_el_access(exp)) if exp is not None else None
        )

    def _cancelar_espera_auth(self):
        espera = getattr(self, "_espera_auth", None)
        self._espera_auth = None
        if espera is not None:
            espera.cancel()

    async def _rechazar_si_sigue_abierto(self):
        if self._plazo_vencido:
            return
        # El 4001 es terminal: un frame ya encolado no puede autenticar después.
        self._plazo_vencido = True
        self._cancelar_espera_auth()
        await self.close(code=CODIGO_NO_AUTENTICADO)

    async def _autenticar_primer_mensaje(self, text_data):
        # El plazo sigue corriendo durante la validación. Cancelarlo aquí dejaría
        # pasar un JWT lento que llegó dentro de la ventana y se resolvió después.
        if self._plazo_vencido:
            return
        if not isinstance(text_data, str) or not text_data or len(text_data) > MAX_BYTES_MENSAJE:
            await self._rechazar_si_sigue_abierto()
            return
        try:
            contenido = json.loads(text_data)
        except ValueError:
            await self._rechazar_si_sigue_abierto()
            return
        token = contenido.get("token") if isinstance(contenido, dict) else None
        if (
            not isinstance(contenido, dict)
            or contenido.get("evento") != "auth"
            or not isinstance(token, str)
            or not token
        ):
            await self._rechazar_si_sigue_abierto()
            return
        usuario = await _usuario_desde_token(token)
        if self._plazo_vencido or usuario is None:
            await self._rechazar_si_sigue_abierto()
            return
        self._autenticado = True
        self._cancelar_espera_auth()
        if self._plazo_vencido:
            return
        await self._entrar(usuario, ya_aceptado=True)

    async def _cerrar_cuando_vence_el_access(self, exp):
        try:
            await asyncio.sleep(max(0, exp - time.time()))
        except asyncio.CancelledError:
            return
        self._cierre_por_exp = None
        if self._plazo_vencido:
            return
        self._plazo_vencido = True
        await self.close(code=CODIGO_NO_AUTENTICADO)

    async def _access_ya_no_sirve(self):
        exp = getattr(self.usuario, "exp", None)
        if exp is not None and exp <= time.time():
            return True
        jti = getattr(self.usuario, "jti", None)
        if not jti:
            return False
        return await database_sync_to_async(_jti_revocado)(jti)

    async def _cortar_si_el_access_ya_no_sirve(self):
        if self._plazo_vencido or not await self._access_ya_no_sirve():
            return False
        self._plazo_vencido = True
        await self.close(code=CODIGO_NO_AUTENTICADO)
        return True

    async def disconnect(self, close_code):
        espera = getattr(self, "_espera_auth", None)
        self._espera_auth = None
        if espera is not None and espera is not asyncio.current_task():
            espera.cancel()
        cierre = getattr(self, "_cierre_por_exp", None)
        self._cierre_por_exp = None
        if cierre is not None and not cierre.done():
            cierre.cancel()
        usuario = getattr(self, "usuario", None)
        if usuario is None:
            return

        for grupo in getattr(self, "grupos", []):
            await self.channel_layer.group_discard(grupo, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if self._plazo_vencido:
            return
        if self.usuario is None:
            await self._autenticar_primer_mensaje(text_data)
            return
        if await self._cortar_si_el_access_ya_no_sirve():
            return
        if text_data is None or len(text_data) > MAX_BYTES_MENSAJE:
            await self.close(code=1009)
            return
        try:
            contenido = json.loads(text_data)
        except ValueError:
            await self._error("JSON_INVALIDO")
            return
        await self.receive_json(contenido)

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict):
            await self._error("MENSAJE_INVALIDO")
            return
        evento = content.get("evento")

        if evento == "ping":
            await self.send_json({"evento": "pong"})
        elif evento == "notificacion.leer":
            notificacion_id = content.get("notificacion_id")
            if not isinstance(notificacion_id, int) or isinstance(notificacion_id, bool):
                await self._error("NOTIFICACION_INVALIDA")
                return
            notificacion = await database_sync_to_async(marcar_leida)(self.usuario.id, notificacion_id)
            if notificacion is None:
                await self._error("NOTIFICACION_NO_ENCONTRADA", notificacion_id=notificacion_id)
            else:
                await self.send_json({"evento": "notificacion.leida", "notificacion_id": notificacion_id})
        else:
            await self._error("EVENTO_DESCONOCIDO")

    async def notificacion_mensaje(self, event):
        if await self._cortar_si_el_access_ya_no_sirve():
            return
        por_usuario = event["por_usuario"]
        # "*" es el valor explícito para un aviso igual para todos (ver
        # consumir_alertas.py). Si no hay una entrada para este usuario ni un "*",
        # el payload no es suyo: no se le entrega (antes esto tomaba la primera
        # entrada del dict al azar, filtrando la notificación de otro usuario).
        datos = por_usuario.get(str(self.usuario.id)) or por_usuario.get("*")
        if datos is None:
            return
        await self.send_json({"evento": event["evento"], "subevento": event.get("subevento", ""), "notificacion": datos})

    async def _error(self, codigo, **extra):
        await self.send_json({"evento": "error", "codigo": codigo, **extra})
