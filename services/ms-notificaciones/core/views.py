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
    DispositivoFCMSerializer,
    ErrorDetalleSerializer,
    NotificacionSerializer,
    SaludSerializer,
)
from core.services import (
    eliminar_dispositivo_fcm,
    marcar_leida,
    marcar_todas_leidas,
    notificaciones_de,
    registrar_dispositivo_fcm,
)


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
