import logging

import redis
from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response
from rest_framework.views import APIView

from chat import presencia, salas, vivo
from chat.permisos import persona_de
from chat.serializers import (
    AbrirPrivadaSerializer,
    ConectadosSerializer,
    ContactosSerializer,
    DetalleErrorSerializer,
    EnviarMensajeSerializer,
    MensajeSerializer,
    PaginaConsultaSerializer,
    PaginaMensajesSerializer,
    SalaResumenSerializer,
    SalaSerializer,
    SaludSerializer,
)

logger = logging.getLogger(__name__)

COMUNES = {
    401: OpenApiResponse(DetalleErrorSerializer, "Falta el access o no es válido."),
    403: OpenApiResponse(DetalleErrorSerializer, "El rol no usa el chat. Solo entran `ADMIN_ESCOLAR` y `PADRE`."),
    503: OpenApiResponse(DetalleErrorSerializer, "No se pudo comprobar la sesión o el plantel."),
}
INVALIDO = OpenApiResponse({"type": "object", "additionalProperties": {}}, "Errores por campo, o `detalle`.")
SIN_SALA = OpenApiResponse(DetalleErrorSerializer, "La sala no existe o no tiene acceso.")


@extend_schema(operation_id="salud", tags=["Salud"], responses=SaludSerializer)
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class SalasView(APIView):
    @extend_schema(
        operation_id="listar_salas",
        tags=["Salas"],
        summary="La sala general del plantel y mis conversaciones privadas",
        responses={200: SalaResumenSerializer(many=True), **COMUNES},
    )
    def get(self, request):
        return Response(SalaResumenSerializer(salas.listar_salas(persona_de(request.user)), many=True).data)

    @extend_schema(
        operation_id="abrir_sala_privada",
        tags=["Salas"],
        summary="Abrir una conversación privada, o recuperar la que ya existe",
        request=AbrirPrivadaSerializer,
        responses={
            200: OpenApiResponse(SalaSerializer, "Ya existía."),
            201: OpenApiResponse(SalaSerializer, "Se creó."),
            400: INVALIDO,
            404: OpenApiResponse(DetalleErrorSerializer, "El destinatario no existe en la institución o no usa el chat."),
            **COMUNES,
        },
    )
    def post(self, request):
        datos = AbrirPrivadaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        sala, creada = salas.abrir_privada(persona_de(request.user), **datos.validated_data)
        return Response(SalaSerializer(sala).data, status=201 if creada else 200)


class _MensajesView(APIView):
    def _sala(self, persona, sala_id):
        raise NotImplementedError

    def _listar(self, request, sala_id=None):
        consulta = PaginaConsultaSerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        sala = self._sala(persona_de(request.user), sala_id)
        mensajes, hay_mas = salas.listar_mensajes(sala, **consulta.validated_data)
        return Response(PaginaMensajesSerializer({"sala": sala, "mensajes": mensajes, "hay_mas": hay_mas}).data)

    def _enviar(self, request, sala_id=None):
        datos = EnviarMensajeSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        persona = persona_de(request.user)
        mensaje = salas.enviar_mensaje(persona, self._sala(persona, sala_id), datos.validated_data["contenido"])
        vivo.emitir_sync(*vivo.aviso_mensaje(mensaje))
        return Response(MensajeSerializer(mensaje).data, status=201)


class MensajesView(_MensajesView):
    def _sala(self, persona, sala_id):
        return salas.buscar_sala(persona, sala_id)

    @extend_schema(
        operation_id="listar_mensajes",
        tags=["Mensajes"],
        summary="Mensajes más recientes de una sala",
        description="Hasta 50, del más antiguo al más nuevo. Para los anteriores, `antes_de` con el primer id.",
        parameters=[PaginaConsultaSerializer],
        responses={200: PaginaMensajesSerializer, 400: INVALIDO, 404: SIN_SALA, **COMUNES},
    )
    def get(self, request, sala_id: int):
        return self._listar(request, sala_id)

    @extend_schema(
        operation_id="enviar_mensaje",
        tags=["Mensajes"],
        summary="Enviar un mensaje a una sala",
        description="Se quitan las etiquetas HTML. Los conectados lo reciben por `/ws/chat/`.",
        request=EnviarMensajeSerializer,
        responses={201: MensajeSerializer, 400: INVALIDO, 404: SIN_SALA, **COMUNES},
    )
    def post(self, request, sala_id: int):
        return self._enviar(request, sala_id)


class MensajesGeneralView(_MensajesView):
    def _sala(self, persona, sala_id):
        return salas.sala_general(persona)

    @extend_schema(
        operation_id="listar_mensajes_general",
        tags=["Mensajes"],
        summary="Mensajes más recientes de la sala general",
        parameters=[PaginaConsultaSerializer],
        responses={200: PaginaMensajesSerializer, 400: INVALIDO, **COMUNES},
    )
    def get(self, request):
        return self._listar(request)

    @extend_schema(
        operation_id="enviar_mensaje_general",
        tags=["Mensajes"],
        summary="Enviar un mensaje a la sala general",
        request=EnviarMensajeSerializer,
        responses={201: MensajeSerializer, 400: INVALIDO, **COMUNES},
    )
    def post(self, request):
        return self._enviar(request)


class LeidoView(APIView):
    @extend_schema(
        operation_id="marcar_mensaje_leido",
        tags=["Mensajes"],
        summary="Marcar un mensaje como leído",
        description="Repetirla no cambia nada. El autor no figura como lector.",
        request=None,
        responses={
            200: MensajeSerializer,
            404: OpenApiResponse(DetalleErrorSerializer, "El mensaje no existe o no tiene acceso."),
            **COMUNES,
        },
    )
    def post(self, request, mensaje_id: int):
        persona = persona_de(request.user)
        mensaje, nueva = salas.marcar_leido(persona, mensaje_id)
        if nueva:
            vivo.emitir_sync(*vivo.aviso_lectura(mensaje, persona.usuario_id))
        return Response(MensajeSerializer(mensaje).data)


class ContactosView(APIView):
    @extend_schema(
        operation_id="listar_contactos",
        tags=["Personas"],
        summary="Cuentas con las que tengo una conversación privada",
        responses={200: ContactosSerializer, **COMUNES},
    )
    def get(self, request):
        return Response({"contactos": salas.contactos(persona_de(request.user))})


class ConectadosView(APIView):
    @extend_schema(
        operation_id="listar_conectados",
        tags=["Personas"],
        summary="Cuentas de mi plantel con el chat abierto",
        responses={200: ConectadosSerializer, **COMUNES},
    )
    def get(self, request):
        try:
            usuarios = presencia.conectados(persona_de(request.user).institucion_id)
        except redis.RedisError:
            logger.warning("No se pudo consultar la presencia en Redis.")
            return Response({"disponible": False, "usuarios": []})
        return Response({"disponible": True, "usuarios": usuarios})
