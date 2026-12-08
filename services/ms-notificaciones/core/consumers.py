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
    grupo_usuario,
    marcar_leida,
    marcar_mensaje_leido,
)

logger = logging.getLogger(__name__)

CODIGO_NO_AUTENTICADO = 4001
PRESENCIA_TTL = 120
MAX_BYTES_MENSAJE = 4096


class NotificacionesConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.usuario = self.scope.get("user")
        self._redis = None
        if self.usuario is None:
            await self.close(code=CODIGO_NO_AUTENTICADO)
            return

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

        await self.accept()
        # En segundo plano: si Redis está lento/caído, no debe retrasar la entrega de
        # mensajes normales (notificaciones, chat) mientras tanto.
        asyncio.create_task(self._guardar_presencia())
        asyncio.create_task(self._anunciar_presencia(conectado=True))

    async def disconnect(self, close_code):
        usuario = getattr(self, "usuario", None)
        if usuario is None:
            return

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
                await database_sync_to_async(marcar_mensaje_leido)(self.usuario, mensaje_id)
            except LookupError:
                await self._error("MENSAJE_NO_ENCONTRADO", mensaje_id=mensaje_id)
        else:
            await self._error("EVENTO_DESCONOCIDO")

    async def notificacion_mensaje(self, event):
        por_usuario = event["por_usuario"]
        datos = por_usuario.get(str(self.usuario.id)) or next(iter(por_usuario.values()))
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
