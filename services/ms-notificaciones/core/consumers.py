"""Consumer WebSocket de notificaciones, chat y presencia (HU-25, HU-27, HU-28).

Presencia: hash de Redis `presencia:{usuario_id}` con un campo por conexión (varias
pestañas) y expiración de 120s que se renueva con cada "ping" del cliente; al cerrar
el socket se borra su campo. Un set `presencia_institucion:{id}` lleva, aparte, quién
tiene al menos una pestaña abierta (lo usa el REST `usuarios_conectados`, HU-28). Si
Redis no responde, se registra el error pero el socket sigue funcionando igual: la
presencia es accesoria, nunca debe romper notificaciones ni chat.
"""
import asyncio
import json
import logging
import time

import redis.asyncio as redis
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings

from core.services import (
    ADMIN_SISTEMA,
    GRUPO_ADMIN_SISTEMA,
    clave_presencia_institucion,
    grupo_admin_escolar,
    grupo_presencia,
    destinos_y_payload_lectura,
    grupo_usuario,
    marcar_leida,
    marcar_mensaje_leido,
)
from core.ws_auth import _jti_revocado, _usuario_desde_token, consulta_trae_token
from shared.jwt_plazos import ESPERA_WSS_SEGUNDOS

logger = logging.getLogger(__name__)

CODIGO_NO_AUTENTICADO = 4001
ESPERA_AUTH_S = ESPERA_WSS_SEGUNDOS
PRESENCIA_TTL = 120
MAX_BYTES_MENSAJE = 4096


def _url_trae_token(scope) -> bool:
    """True si la URL trae la clave `token`. El valor no se lee: no es credencial."""
    if scope.get("token_en_url"):
        return True
    consulta = (scope.get("query_string") or b"").decode("utf-8", "replace")
    return consulta_trae_token(consulta)


class NotificacionesConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self._redis = None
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

        self.grupo_presencia = grupo_presencia(self.usuario.institucion_id) if self.usuario.institucion_id else None
        if self.grupo_presencia:
            self.grupos.append(self.grupo_presencia)

        # auth.ok (o accept) sale antes de unirse a los grupos: un evento del
        # canal no puede adelantarse al mensaje que declara la sesión abierta.
        if not ya_aceptado:
            await self.accept()
        if ya_aceptado:
            await self.send_json({"evento": "auth.ok"})

        for grupo in self.grupos:
            await self.channel_layer.group_add(grupo, self.channel_name)
        # En segundo plano: si Redis está lento/caído, no debe retrasar la entrega de
        # mensajes normales (notificaciones, chat) mientras tanto. Se guarda la
        # referencia (y se espera en disconnect) para que una desconexión rápida no
        # borre la presencia ANTES de que esto termine de escribirla.
        self._tareas_presencia = [
            asyncio.create_task(self._guardar_presencia()),
            asyncio.create_task(self._anunciar_presencia(conectado=True)),
        ]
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

        for tarea in getattr(self, "_tareas_presencia", []):
            try:
                await tarea
            except Exception:  # noqa: BLE001 - ya se registró dentro de la propia tarea
                pass

        for grupo in getattr(self, "grupos", []):
            await self.channel_layer.group_discard(grupo, self.channel_name)

        conexiones_restantes = 0
        try:
            cliente = self._cliente_redis()
            await cliente.hdel(self._clave_presencia(), self.channel_name)
            conexiones_restantes = await cliente.hlen(self._clave_presencia())
            if not conexiones_restantes and usuario.institucion_id:
                await cliente.srem(clave_presencia_institucion(usuario.institucion_id), usuario.id)
        except Exception:  # noqa: BLE001
            logger.warning("No se pudo limpiar la presencia en Redis.", exc_info=True)
        finally:
            await self._cerrar_redis()

        if not conexiones_restantes:
            await self._anunciar_presencia(conectado=False)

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
            await self._renovar_presencia()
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
        elif evento == "chat.leer":
            mensaje_id = content.get("mensaje_id")
            if not isinstance(mensaje_id, int) or isinstance(mensaje_id, bool):
                await self._error("MENSAJE_INVALIDO")
                return
            try:
                mensaje = await database_sync_to_async(marcar_mensaje_leido)(self.usuario, mensaje_id)
            except LookupError:
                await self._error("MENSAJE_NO_ENCONTRADO", mensaje_id=mensaje_id)
                return
            # Se emite con `await` directo (no async_to_sync, que abriría un loop
            # aparte dentro de este mismo consumer ya async) — ver services.py.
            destinos, payload = await database_sync_to_async(destinos_y_payload_lectura)(mensaje, self.usuario.id)
            try:
                for grupo in destinos:
                    await self.channel_layer.group_send(
                        grupo, {"type": "chat.leido", "evento": "chat.leido", "lectura": payload}
                    )
            except Exception:  # noqa: BLE001 - la lectura ya quedó guardada; solo falla el aviso en vivo
                logger.warning("No se pudo emitir el estado de entrega en tiempo real.", exc_info=True)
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

    async def chat_mensaje(self, event):
        if await self._cortar_si_el_access_ya_no_sirve():
            return
        await self.send_json({"evento": event.get("evento", "chat.mensaje"), "mensaje": event.get("mensaje", {})})

    async def chat_leido(self, event):
        if await self._cortar_si_el_access_ya_no_sirve():
            return
        await self.send_json({"evento": event.get("evento", "chat.leido"), "lectura": event.get("lectura", {})})

    async def presencia_cambio(self, event):
        if await self._cortar_si_el_access_ya_no_sirve():
            return
        if event["usuario_id"] == self.usuario.id:
            return
        await self.send_json({"evento": "presencia.cambio", "usuario_id": event["usuario_id"], "conectado": event["conectado"]})

    async def _anunciar_presencia(self, conectado):
        destinos = [GRUPO_ADMIN_SISTEMA]
        if self.grupo_presencia:
            destinos.append(self.grupo_presencia)
        mensaje = {"type": "presencia.cambio", "usuario_id": self.usuario.id, "conectado": conectado}
        try:
            for grupo in destinos:
                await self.channel_layer.group_send(grupo, mensaje)
        except Exception:  # noqa: BLE001 - la presencia es accesoria: nunca cierra el socket
            logger.warning("No se pudo anunciar el cambio de presencia.", exc_info=True)

    async def _error(self, codigo, **extra):
        await self.send_json({"evento": "error", "codigo": codigo, **extra})

    def _clave_presencia(self):
        return f"presencia:{self.usuario.id}"

    def _cliente_redis(self):
        if self._redis is None:
            self._redis = redis.from_url(
                settings.REDIS_URL, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
            )
        return self._redis

    async def _cerrar_redis(self):
        if self._redis is not None:
            try:
                await self._redis.aclose()
            except Exception:  # noqa: BLE001
                pass
            self._redis = None

    async def _guardar_presencia(self):
        try:
            cliente = self._cliente_redis()
            clave = self._clave_presencia()
            await cliente.hset(clave, self.channel_name, "ACTIVO")
            await cliente.expire(clave, PRESENCIA_TTL)
            if self.usuario.institucion_id:
                await cliente.sadd(clave_presencia_institucion(self.usuario.institucion_id), self.usuario.id)
        except Exception:  # noqa: BLE001 - la presencia es accesoria: no cierra el socket
            logger.warning("No se pudo guardar la presencia en Redis.", exc_info=True)

    async def _renovar_presencia(self):
        try:
            await self._cliente_redis().expire(self._clave_presencia(), PRESENCIA_TTL)
        except Exception:  # noqa: BLE001
            logger.warning("No se pudo renovar la presencia en Redis.", exc_info=True)
