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
from core.ws_auth import _usuario_desde_token

logger = logging.getLogger(__name__)

CODIGO_NO_AUTENTICADO = 4001
AUTH_TIMEOUT_SECONDS = 5
PRESENCIA_TTL = 120
MAX_BYTES_MENSAJE = 4096


class NotificacionesConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.usuario = None
        self._redis = None
        self.grupos = []
        self.grupo_presencia = None
        self._tareas_presencia = []
        await self.accept()
        self._auth_timeout_task = asyncio.create_task(self._cerrar_si_no_autenticado())

    async def disconnect(self, close_code):
        auth_timeout = getattr(self, "_auth_timeout_task", None)
        if auth_timeout is not None and not auth_timeout.done():
            auth_timeout.cancel()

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
        if text_data is None or len(text_data) > MAX_BYTES_MENSAJE:
            await self.close(code=1009)
            return
        try:
            contenido = json.loads(text_data)
        except ValueError:
            if self.usuario is None:
                await self.close(code=CODIGO_NO_AUTENTICADO)
                return
            await self._error("JSON_INVALIDO")
            return
        await self.receive_json(contenido)

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict):
            if self.usuario is None:
                await self.close(code=CODIGO_NO_AUTENTICADO)
                return
            await self._error("MENSAJE_INVALIDO")
            return

        if self.usuario is None:
            await self._autenticar(content)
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

    async def _autenticar(self, content):
        if content.get("evento") != "auth":
            await self.close(code=CODIGO_NO_AUTENTICADO)
            return

        usuario = await _usuario_desde_token(content.get("access_token"))
        if usuario is None:
            await self.close(code=CODIGO_NO_AUTENTICADO)
            return

        self.usuario = usuario
        auth_timeout = getattr(self, "_auth_timeout_task", None)
        if auth_timeout is not None and not auth_timeout.done():
            auth_timeout.cancel()

        self.grupos = [grupo_usuario(self.usuario.id)]
        if self.usuario.rol == ADMIN_SISTEMA:
            self.grupos.append(GRUPO_ADMIN_SISTEMA)
        elif self.usuario.rol == "ADMIN_ESCOLAR" and self.usuario.institucion_id:
            self.grupos.append(grupo_admin_escolar(self.usuario.institucion_id))

        self.grupo_presencia = grupo_presencia(self.usuario.institucion_id) if self.usuario.institucion_id else None
        if self.grupo_presencia:
            self.grupos.append(self.grupo_presencia)

        for grupo in self.grupos:
            await self.channel_layer.group_add(grupo, self.channel_name)

        await self.send_json({"evento": "auth.ok"})
        # La presencia empieza después de autenticar y registrar los grupos.
        self._tareas_presencia = [
            asyncio.create_task(self._guardar_presencia()),
            asyncio.create_task(self._anunciar_presencia(conectado=True)),
        ]

    async def _cerrar_si_no_autenticado(self):
        await asyncio.sleep(AUTH_TIMEOUT_SECONDS)
        if self.usuario is None:
            await self.close(code=CODIGO_NO_AUTENTICADO)

    async def notificacion_mensaje(self, event):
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
        await self.send_json({"evento": event.get("evento", "chat.mensaje"), "mensaje": event.get("mensaje", {})})

    async def chat_leido(self, event):
        await self.send_json({"evento": event.get("evento", "chat.leido"), "lectura": event.get("lectura", {})})

    async def presencia_cambio(self, event):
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
