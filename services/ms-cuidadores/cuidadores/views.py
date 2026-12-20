from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import GenericAPIView
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from cuidadores import autorizaciones, puertos
from cuidadores.authentication import TokenServicioInterno
from cuidadores.models import AutorizacionCuidador
from cuidadores.serializers import (
    AutorizacionDetalleSerializer,
    AutorizacionSerializer,
    DetalleErrorSerializer,
    FiltrosSerializer,
    HealthSerializer,
    RechazoSerializer,
    SolicitudFijoSerializer,
    TemporalSerializer,
    TitularSerializer,
)

NO_AUTENTICADO = OpenApiResponse(DetalleErrorSerializer, "Falta el access, no es válido o fue revocado.")
SIN_PERMISO = OpenApiResponse(DetalleErrorSerializer, "El rol no consulta autorizaciones.")
SIN_STEP_UP = OpenApiResponse(DetalleErrorSerializer, "El rol no permite la operación, o falta `step_up: true`.")
NO_ENCONTRADA = OpenApiResponse(DetalleErrorSerializer, "No existe entre las autorizaciones visibles para la cuenta.")
DATOS_INVALIDOS = OpenApiResponse(OpenApiTypes.OBJECT, "Errores por campo: `{\"campo\": [\"mensaje\"]}`.")
PADRE_SIN_PERMISO = OpenApiResponse(
    DetalleErrorSerializer, "No es `PADRE`, falta `step_up: true`, o el estudiante no está vinculado a su cuenta."
)
NO_DISPONIBLE = OpenApiResponse(
    DetalleErrorSerializer, "ms-estudiantes o el almacén de fotos no responden. No se concede nada."
)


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


class SolicitudFijoView(APIView):
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="solicitar_fijo",
        tags=["Autorizaciones"],
        summary="Solicitar la autorización de un cuidador fijo",
        description=(
            "Solo `PADRE`, con `step_up: true`, representante vigente del estudiante según ms-estudiantes. "
            "Queda `PENDIENTE` y no ocupa cupo. Si otro padre ya registró a esa persona, se reutiliza sin "
            "cambiar sus datos, su foto ni su correo."
        ),
        request={"multipart/form-data": SolicitudFijoSerializer},
        responses={
            201: AutorizacionDetalleSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: PADRE_SIN_PERMISO,
            409: OpenApiResponse(DetalleErrorSerializer, "Ya tiene una solicitud o autorización para el estudiante."),
            503: NO_DISPONIBLE,
        },
    )
    def post(self, request):
        datos = SolicitudFijoSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        datos = dict(datos.validated_data)
        autorizacion = autorizaciones.solicitar_fijo(
            request.user,
            foto=datos.pop("foto_documento"),
            vinculos=puertos.vinculos(request.auth),
            almacen=puertos.almacen(),
            **datos,
        )
        return _responder(autorizacion, status.HTTP_201_CREATED)


class TemporalView(APIView):
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="crear_temporal",
        tags=["Autorizaciones"],
        summary="Autorizar a un cuidador temporal",
        description=(
            "Solo `PADRE`, con `step_up: true`, representante vigente del estudiante según ms-estudiantes. "
            "Nace `APROBADA`, con un rango de 1 a 7 días, y ocupa cupo."
        ),
        request={"multipart/form-data": TemporalSerializer},
        responses={
            201: AutorizacionDetalleSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: PADRE_SIN_PERMISO,
            409: OpenApiResponse(DetalleErrorSerializer, "El estudiante ya tiene 5 autorizaciones vigentes."),
            503: NO_DISPONIBLE,
        },
    )
    def post(self, request):
        datos = TemporalSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        datos = dict(datos.validated_data)
        autorizacion = autorizaciones.crear_temporal(
            request.user,
            foto=datos.pop("foto_documento"),
            vinculos=puertos.vinculos(request.auth),
            almacen=puertos.almacen(),
            **datos,
        )
        return _responder(autorizacion, status.HTTP_201_CREATED)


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


class AutorizacionAprobarView(APIView):
    @extend_schema(
        operation_id="aprobar_autorizacion",
        tags=["Autorizaciones"],
        summary="Aprobar la solicitud de un cuidador fijo",
        description=(
            "Solo `ADMIN_ESCOLAR`, con `step_up: true`. Ocupa cupo. Si el fijo aún no tiene cuenta, se crea "
            "después de aprobar y recibe su clave temporal por correo. Si la cuenta falla, la autorización "
            "queda aprobada y repetir esta llamada reintenta solo la cuenta."
        ),
        request=None,
        responses={
            200: AutorizacionDetalleSerializer,
            401: NO_AUTENTICADO,
            403: SIN_STEP_UP,
            404: NO_ENCONTRADA,
            409: OpenApiResponse(
                DetalleErrorSerializer, "Ya fue resuelta, el estudiante no tiene cupo, o su firma no es válida."
            ),
            503: OpenApiResponse(DetalleErrorSerializer, "Quedó aprobada, pero no se pudo crear la cuenta del fijo."),
        },
    )
    def post(self, request, pk: int):
        return _responder(autorizaciones.aprobar(request.user, pk, cuentas=puertos.cuentas()))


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
            "`ADMIN_ESCOLAR`, el `PADRE` que la solicitó u otro representante vigente del estudiante, con "
            "`step_up: true`. Libera el cupo. Al confirmarse publica `autorizacion.revocada` en la cola "
            "`retiros.revocaciones`."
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
            503: OpenApiResponse(
                DetalleErrorSerializer, "ms-estudiantes no responde y no hay otra forma de comprobar."
            ),
        },
    )
    def post(self, request, pk: int):
        return _responder(autorizaciones.revocar(request.user, pk, vinculos=puertos.vinculos(request.auth)))


class TitularInternoView(APIView):
    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="autorizar_titular",
        tags=["Internos"],
        summary="Crear el pase del propio padre al quedar vigente su vínculo",
        description=(
            "Solo para ms-estudiantes, con `X-Internal-Service-Token`. Crea el cuidador `es_titular` y su "
            "autorización aprobada, fuera del cupo y sin otra cuenta. Repetir la llamada devuelve el mismo pase."
        ),
        request=TitularSerializer,
        responses={
            200: AutorizacionDetalleSerializer,
            400: DATOS_INVALIDOS,
            401: OpenApiResponse(DetalleErrorSerializer, "Falta el token de servicio o no es válido."),
        },
    )
    def post(self, request):
        datos = TitularSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        return _responder(autorizaciones.autorizar_titular(**datos.validated_data))


def _responder(autorizacion: AutorizacionCuidador, codigo: int = status.HTTP_200_OK) -> Response:
    return Response(AutorizacionDetalleSerializer(autorizacion).data, status=codigo)
