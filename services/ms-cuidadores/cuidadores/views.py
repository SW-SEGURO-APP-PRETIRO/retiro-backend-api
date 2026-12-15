from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import GenericAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from cuidadores import autorizaciones
from cuidadores.models import AutorizacionCuidador
from cuidadores.serializers import (
    AutorizacionDetalleSerializer,
    AutorizacionSerializer,
    DetalleErrorSerializer,
    FiltrosSerializer,
    HealthSerializer,
    RechazoSerializer,
)

NO_AUTENTICADO = OpenApiResponse(DetalleErrorSerializer, "Falta el access, no es válido o fue revocado.")
SIN_PERMISO = OpenApiResponse(DetalleErrorSerializer, "El rol no consulta autorizaciones.")
SIN_STEP_UP = OpenApiResponse(DetalleErrorSerializer, "El rol no permite la operación, o falta `step_up: true`.")
NO_ENCONTRADA = OpenApiResponse(DetalleErrorSerializer, "No existe entre las autorizaciones visibles para la cuenta.")
DATOS_INVALIDOS = OpenApiResponse(OpenApiTypes.OBJECT, "Errores por campo: `{\"campo\": [\"mensaje\"]}`.")


class SinVinculos:
    """Ocupa el lugar de la consulta a `ms-estudiantes`, todavía sin conectar: nunca concede acceso."""

    def es_representante(self, **datos) -> bool:
        return False


@extend_schema(tags=["Infraestructura"], responses={200: HealthSerializer})
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class PaginacionAutorizaciones(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class AutorizacionListView(GenericAPIView):
    serializer_class = AutorizacionSerializer
    pagination_class = PaginacionAutorizaciones
    queryset = AutorizacionCuidador.objects.none()

    @extend_schema(
        operation_id="listar_autorizaciones",
        tags=["Autorizaciones"],
        summary="Listar autorizaciones, de la más reciente a la más antigua",
        description=(
            "`ADMIN_ESCOLAR` ve las de su plantel. `PADRE` ve las que solicitó y su propio pase. "
            "`CUIDADOR_FIJO` ve las suyas aprobadas o revocadas."
        ),
        parameters=[FiltrosSerializer],
        responses={
            200: AutorizacionSerializer(many=True),
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: SIN_PERMISO,
            404: OpenApiResponse(DetalleErrorSerializer, "La página pedida no existe."),
        },
    )
    def get(self, request):
        filtros = FiltrosSerializer(data=request.query_params)
        filtros.is_valid(raise_exception=True)
        consulta = autorizaciones.visibles(request.user).filter(**filtros.validated_data).order_by("-pk")
        return self.get_paginated_response(AutorizacionSerializer(self.paginate_queryset(consulta), many=True).data)


class AutorizacionDetailView(APIView):
    @extend_schema(
        operation_id="ver_autorizacion",
        tags=["Autorizaciones"],
        summary="Ver una autorización, con la cédula del cuidador",
        responses={
            200: AutorizacionDetalleSerializer,
            401: NO_AUTENTICADO,
            403: SIN_PERMISO,
            404: NO_ENCONTRADA,
        },
    )
    def get(self, request, pk: int):
        return _responder(autorizaciones.obtener(request.user, pk))


class AutorizacionRechazarView(APIView):
    @extend_schema(
        operation_id="rechazar_autorizacion",
        tags=["Autorizaciones"],
        summary="Rechazar la solicitud de un cuidador fijo",
        description="Solo `ADMIN_ESCOLAR`, con `step_up: true`.",
        request=RechazoSerializer,
        responses={
            200: AutorizacionDetalleSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: SIN_STEP_UP,
            404: NO_ENCONTRADA,
            409: OpenApiResponse(DetalleErrorSerializer, "La solicitud ya fue resuelta, o su firma no es válida."),
        },
    )
    def post(self, request, pk: int):
        datos = RechazoSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        return _responder(
            autorizaciones.rechazar(request.user, pk, motivo=datos.validated_data["motivo_rechazo"])
        )


class AutorizacionRevocarView(APIView):
    @extend_schema(
        operation_id="revocar_autorizacion",
        tags=["Autorizaciones"],
        summary="Revocar una autorización vigente",
        description=(
            "`ADMIN_ESCOLAR`, o el `PADRE` que la solicitó, con `step_up: true`. Libera el cupo. Todavía no "
            "publica `autorizacion.revocada`, ni permite que revoque otro representante del estudiante."
        ),
        request=None,
        responses={
            200: AutorizacionDetalleSerializer,
            401: NO_AUTENTICADO,
            403: SIN_STEP_UP,
            404: NO_ENCONTRADA,
            409: OpenApiResponse(
                DetalleErrorSerializer, "No está vigente, es el pase del propio padre, o su firma no es válida."
            ),
        },
    )
    def post(self, request, pk: int):
        return _responder(autorizaciones.revocar(request.user, pk, vinculos=SinVinculos()))


def _responder(autorizacion: AutorizacionCuidador) -> Response:
    return Response(AutorizacionDetalleSerializer(autorizacion).data)
