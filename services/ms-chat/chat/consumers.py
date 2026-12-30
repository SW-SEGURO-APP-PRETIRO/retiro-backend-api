"""WebSocket del chat: `/ws/chat/`.

El primer mensaje debe ser `{"evento": "auth", "token": "<access>"}` y validarse en 5 segundos
(contracts/jwt.md). Hasta el `auth.ok` el socket no pertenece a ningún grupo.
"""
import asyncio
import contextlib
import json
import logging
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from chat import presencia, salas, vivo
from chat.permisos import persona_de
from chat.ws_auth import jti_revocado, url_trae_token, usuario_desde_access
from shared.jwt_plazos import ESPERA_WSS_SEGUNDOS

logger = logging.getLogger(__name__)

NO_AUTENTICADO = 4001
ROL_SIN_ACCESO = 4003
DEMASIADO_GRANDE = 1009
# 2000 caracteres de varios bytes, escapados, más el resto del JSON.
MAX_CARACTERES = 16_384


class ChatConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.persona = None
        self.usuario = None
        self.cerrado = False
        self.tareas = []
        self.redis = None
        # Se acepta antes de cerrar: si no, el navegador ve 1006 en vez del código.
        await self.accept()
        if url_trae_token(self.scope.get("query_string") or b""):
            await self._cerrar(NO_AUTENTICADO)
            return
        self.espera = self._programar(self._cerrar_en(ESPERA_WSS_SEGUNDOS))

    async def disconnect(self, code):
        self.cerrado = True
        for tarea in self.tareas:
            tarea.cancel()
        # Se espera a que terminen: una presencia a medio guardar no debe quedar después de borrarla.
        await asyncio.gather(*self.tareas, return_exceptions=True)
        if self.persona is None:
            return
        for grupo in self._grupos():
            await self.channel_layer.group_discard(grupo, self.channel_name)
        await self._despedir_presencia()

    async def receive(self, text_data=None, bytes_data=None):
        if self.cerrado:
            return
        if self.persona is None:
            await self._autenticar(text_data)
            return
        if await self._cortar_si_no_vale():
            return
        if text_data is None or len(text_data) > MAX_CARACTERES:
            await self._cerrar(DEMASIADO_GRANDE)
            return
        try:
            contenido = json.loads(text_data)
        except ValueError:
            contenido = None
        if not isinstance(contenido, dict):
            await self._error("MENSAJE_INVALIDO")
            return
        accion = {
            "ping": self._ping,
            "chat.enviar": self._enviar,
            "chat.leer": self._leer,
        }.get(str(contenido.get("evento")))
        if accion is None:
            await self._error("EVENTO_DESCONOCIDO")
            return
        await accion(contenido)

    # Sesión

    async def _autenticar(self, texto):
        usuario = None
        if isinstance(texto, str) and len(texto) <= MAX_CARACTERES:
            with contextlib.suppress(ValueError):
                primero = json.loads(texto)
                if (
                    isinstance(primero, dict)
                    and primero.get("evento") == "auth"
                    and isinstance(primero.get("token"), str)
                ):
                    usuario = await database_sync_to_async(usuario_desde_access)(primero["token"])
        # El plazo siguió corriendo mientras se validaba.
        if self.cerrado:
            return
        if usuario is None:
            await self._cerrar(NO_AUTENTICADO)
            return
        persona = persona_de(usuario)
        if persona is None:
            await self._cerrar(ROL_SIN_ACCESO)
            return
        self.espera.cancel()
        self.usuario, self.persona = usuario, persona
        # Primero los grupos: después del auth.ok ya no se pierde ningún aviso.
        for grupo in self._grupos():
            await self.channel_layer.group_add(grupo, self.channel_name)
        await self._enviar_json({"evento": "auth.ok"})
        self._programar(self._cerrar_en(usuario.exp - time.time()))
        self._programar(self._mantener_presencia())

    def _grupos(self) -> list[str]:
        plantel, cuenta = self.persona.institucion_id, self.persona.usuario_id
        return [vivo.grupo_plantel(plantel), vivo.grupo_cuenta(plantel, cuenta)]

    def _programar(self, corrutina):
        tarea = asyncio.create_task(corrutina)
        self.tareas.append(tarea)
        return tarea

    async def _cerrar_en(self, segundos: float):
        await asyncio.sleep(max(0, segundos))
        await self._cerrar(NO_AUTENTICADO)

    async def _cerrar(self, codigo: int):
        if not self.cerrado:
            self.cerrado = True
            await self.close(code=codigo)

    async def _cortar_si_no_vale(self) -> bool:
        if self.cerrado:
            return True
        if self.usuario.exp > time.time() and not await database_sync_to_async(jti_revocado)(self.usuario.jti):
            return False
        await self._cerrar(NO_AUTENTICADO)
        return True

    # Eventos del cliente

    async def _ping(self, _contenido):
        await self._enviar_json({"evento": "pong"})

    async def _enviar(self, contenido):
        sala_id, texto = contenido.get("sala_id"), contenido.get("contenido")
        if type(sala_id) is not int or not isinstance(texto, str):
            await self._error("MENSAJE_INVALIDO")
            return
        try:
            destinos, datos = await database_sync_to_async(self._guardar_mensaje)(sala_id, texto)
        except salas.NoEncontrado:
            await self._error("SALA_NO_ENCONTRADA", sala_id=sala_id)
        except salas.DatoInvalido:
            await self._error("MENSAJE_INVALIDO", sala_id=sala_id)
        else:
            await vivo.emitir(destinos, datos)

    def _guardar_mensaje(self, sala_id: int, texto: str):
        sala = salas.buscar_sala(self.persona, sala_id)
        return vivo.aviso_mensaje(salas.enviar_mensaje(self.persona, sala, texto))

    async def _leer(self, contenido):
        mensaje_id = contenido.get("mensaje_id")
        if type(mensaje_id) is not int:
            await self._error("MENSAJE_INVALIDO")
            return
        try:
            aviso = await database_sync_to_async(self._guardar_lectura)(mensaje_id)
        except salas.NoEncontrado:
            await self._error("MENSAJE_NO_ENCONTRADO", mensaje_id=mensaje_id)
            return
        if aviso is not None:
            await vivo.emitir(*aviso)

    def _guardar_lectura(self, mensaje_id: int):
        mensaje, nueva = salas.marcar_leido(self.persona, mensaje_id)
        return vivo.aviso_lectura(mensaje, self.persona.usuario_id) if nueva else None

    # Salida

    async def chat_evento(self, event):
        """Lo que llega por los grupos: mensajes, lecturas y presencia."""
        if not await self._cortar_si_no_vale():
            await self._enviar_json(event["datos"])

    async def _error(self, codigo: str, **datos):
        await self._enviar_json({"evento": "error", "codigo": codigo, **datos})

    async def _enviar_json(self, datos: dict):
        await self.send(text_data=json.dumps(datos, ensure_ascii=False))

    # Presencia. Es accesoria: si Redis falla, el chat sigue.

    async def _mantener_presencia(self):
        while True:
            try:
                self.redis = self.redis or presencia.cliente_async()
                plantel, cuenta = self.persona.institucion_id, self.persona.usuario_id
                if await presencia.anotar(self.redis, plantel, cuenta, self.channel_name):
                    await self._avisar_presencia(True)
            except Exception:  # noqa: BLE001
                logger.warning("No se pudo guardar la presencia en Redis.", exc_info=True)
            await asyncio.sleep(presencia.RENOVACION_SEGUNDOS)

    async def _despedir_presencia(self):
        if self.redis is None:
            return
        try:
            plantel, cuenta = self.persona.institucion_id, self.persona.usuario_id
            if await presencia.quitar(self.redis, plantel, cuenta, self.channel_name):
                await self._avisar_presencia(False)
            await self.redis.aclose()
        except Exception:  # noqa: BLE001
            logger.warning("No se pudo borrar la presencia en Redis.", exc_info=True)

    async def _avisar_presencia(self, conectado: bool):
        await vivo.emitir(
            [vivo.grupo_plantel(self.persona.institucion_id)],
            {"evento": "presencia.cambio", "usuario_id": self.persona.usuario_id, "conectado": conectado},
        )
