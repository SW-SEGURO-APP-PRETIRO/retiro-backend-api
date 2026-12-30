from django.conf import settings
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.serializers import (
    ActualizadasSerializer,
    ContactosSerializer,
    CrearSalaPrivadaSerializer,
    DispositivoFCMSerializer,
    EnviarMensajeChatSerializer,
    ErrorDetalleSerializer,
    MensajeChatSerializer,
    NotificacionSerializer,
    SalaChatSerializer,
    SalaConMensajesSerializer,
    SaludSerializer,
    UsuariosConectadosSerializer,
)
from core.services import (
    adjuntar_ultimo_mensaje,
    crear_o_obtener_sala_privada,
    eliminar_dispositivo_fcm,
    enviar_mensaje_sala,
    listar_contactos_chat,
    listar_mensajes_sala,
    emitir_lectura_mensaje_sync,
    listar_salas_de,
    marcar_leida,
    marcar_mensaje_leido,
    marcar_todas_leidas,
    notificaciones_de,
    registrar_dispositivo_fcm,
    usuarios_conectados,
)


def _institucion_id_de_query(request):
    """Lee `?institucion_id=` de forma segura: (valor_o_None, error_o_None). Un
    valor no numérico debe dar 400, no un 500 por ValueError sin manejar."""
    crudo = request.query_params.get("institucion_id")
    if crudo is None:
        return None, None
    try:
        return int(crudo), None
    except ValueError:
        return None, Response({"detalle": "institucion_id debe ser un entero."}, status=400)


@extend_schema(responses=SaludSerializer)
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class NotificacionPaginacion(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class NotificacionListView(ListAPIView):
    """GET /api/v1/notificaciones/ — historial del usuario autenticado (HU-26)."""

    serializer_class = NotificacionSerializer
    pagination_class = NotificacionPaginacion
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return notificaciones_de(self.request.user.id).order_by("-creada_en")


class MarcarLeidaView(APIView):
    """POST /api/v1/notificaciones/<id>/leida/ (HU-26)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: NotificacionSerializer, 404: ErrorDetalleSerializer})
    def post(self, request, notificacion_id):
        notificacion = marcar_leida(request.user.id, notificacion_id)
        if notificacion is None:
            return Response({"detalle": "No encontrada"}, status=404)
        return Response(NotificacionSerializer(notificacion).data)


class MarcarTodasLeidasView(APIView):
    """POST /api/v1/notificaciones/leidas/ — marca todo el historial propio como leído (HU-26)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses=ActualizadasSerializer)
    def post(self, request):
        actualizadas = marcar_todas_leidas(request.user.id)
        return Response({"actualizadas": actualizadas})


# Chat obsoleto en este servicio: lo atiende ms-chat y sale de aquí en #43.
class SalaChatListCreateView(APIView):
    """GET lista mis salas generales; POST inicia/recupera una conversación privada."""

    permission_classes = [IsAuthenticated]

    @extend_schema(deprecated=True, responses=SalaChatSerializer(many=True))
    def get(self, request):
        institucion_id, error = _institucion_id_de_query(request)
        if error:
            return error
        salas = listar_salas_de(request.user, institucion_id=institucion_id)
        adjuntar_ultimo_mensaje(salas)
        return Response(SalaChatSerializer(salas, many=True).data)

    @extend_schema(
        deprecated=True,
        request=CrearSalaPrivadaSerializer,
        responses={201: SalaChatSerializer, 409: ErrorDetalleSerializer},
    )
    def post(self, request):
        serializer = CrearSalaPrivadaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            sala = crear_o_obtener_sala_privada(
                request.user,
                serializer.validated_data["destinatario_id"],
                serializer.validated_data["nombre"],
                institucion_id=serializer.validated_data["institucion_id"],
            )
        except ValueError as exc:
            return Response({"detalle": str(exc)}, status=409)
        return Response(SalaChatSerializer(sala).data, status=201)


class SalaMensajesView(APIView):
    """GET/POST sobre una sala específica (general o privada) por su id."""

    permission_classes = [IsAuthenticated]

    @extend_schema(deprecated=True, responses={200: SalaConMensajesSerializer, 404: ErrorDetalleSerializer})
    def get(self, request, sala_id):
        try:
            sala, mensajes = listar_mensajes_sala(request.user, sala_id=sala_id)
        except LookupError as exc:
            return Response({"detalle": str(exc)}, status=404)
        return Response({"sala": SalaChatSerializer(sala).data, "mensajes": MensajeChatSerializer(mensajes, many=True).data})

    @extend_schema(
        deprecated=True,
        request=EnviarMensajeChatSerializer,
        responses={201: MensajeChatSerializer, 400: ErrorDetalleSerializer, 404: ErrorDetalleSerializer},
    )
    def post(self, request, sala_id):
        serializer = EnviarMensajeChatSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            mensaje = enviar_mensaje_sala(request.user, sala_id=sala_id, contenido=serializer.validated_data["contenido"])
        except LookupError as exc:
            return Response({"detalle": str(exc)}, status=404)
        except ValueError as exc:
            return Response({"detalle": str(exc)}, status=400)
        return Response(MensajeChatSerializer(mensaje).data, status=201)


class SalaGeneralMensajesView(APIView):
    """Atajo a la sala general: GET/POST con `institucion_id` como query/body param."""

    permission_classes = [IsAuthenticated]

    @extend_schema(deprecated=True, responses={200: SalaConMensajesSerializer, 404: ErrorDetalleSerializer})
    def get(self, request):
        institucion_id, error = _institucion_id_de_query(request)
        if error:
            return error
        try:
            sala, mensajes = listar_mensajes_sala(request.user, institucion_id=institucion_id)
        except LookupError as exc:
            return Response({"detalle": str(exc)}, status=404)
        return Response({"sala": SalaChatSerializer(sala).data, "mensajes": MensajeChatSerializer(mensajes, many=True).data})

    @extend_schema(
        deprecated=True,
        request=EnviarMensajeChatSerializer,
        responses={201: MensajeChatSerializer, 400: ErrorDetalleSerializer, 404: ErrorDetalleSerializer},
    )
    def post(self, request):
        serializer = EnviarMensajeChatSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            mensaje = enviar_mensaje_sala(
                request.user,
                institucion_id=serializer.validated_data["institucion_id"],
                contenido=serializer.validated_data["contenido"],
            )
        except LookupError as exc:
            return Response({"detalle": str(exc)}, status=404)
        except ValueError as exc:
            return Response({"detalle": str(exc)}, status=400)
        return Response(MensajeChatSerializer(mensaje).data, status=201)


class ContactosChatView(APIView):
    """GET /api/v1/chat/contactos/ — ids de usuarios con los que ya comparto una sala (HU-28)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(deprecated=True, responses=ContactosSerializer)
    def get(self, request):
        return Response({"contactos": listar_contactos_chat(request.user)})


class UsuariosConectadosView(APIView):
    """GET /api/v1/chat/conectados/ — quién está en línea en mi institución (HU-28)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(deprecated=True, responses=UsuariosConectadosSerializer)
    def get(self, request):
        institucion_id, error = _institucion_id_de_query(request)
        if error:
            return error
        disponible, usuarios = usuarios_conectados(request.user, institucion_id)
        return Response({"disponible": disponible, "usuarios": usuarios})


class MarcarMensajeLeidoView(APIView):
    """POST /api/v1/chat/mensajes/<id>/leido/ — estado de entrega (documento de
    arquitectura 3.4). Lo avisa en vivo a la sala vía Channels."""

    permission_classes = [IsAuthenticated]

    @extend_schema(deprecated=True, request=None, responses={200: MensajeChatSerializer, 404: ErrorDetalleSerializer})
    def post(self, request, mensaje_id):
        try:
            mensaje = marcar_mensaje_leido(request.user, mensaje_id)
        except LookupError as exc:
            return Response({"detalle": str(exc)}, status=404)
        emitir_lectura_mensaje_sync(mensaje, request.user.id)
        return Response(MensajeChatSerializer(mensaje).data)


class DispositivoFCMView(APIView):
    """POST registra/actualiza el token de FCM del dispositivo; DELETE lo elimina
    (p. ej. al cerrar sesión). HU-25: así sabemos a qué dispositivo mandarle el push."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=DispositivoFCMSerializer, responses={204: None})
    def post(self, request):
        serializer = DispositivoFCMSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        registrar_dispositivo_fcm(request.user.id, serializer.validated_data["token"])
        return Response(status=204)

    @extend_schema(request=DispositivoFCMSerializer, responses={204: None})
    def delete(self, request):
        serializer = DispositivoFCMSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        eliminar_dispositivo_fcm(request.user.id, serializer.validated_data["token"])
        return Response(status=204)
