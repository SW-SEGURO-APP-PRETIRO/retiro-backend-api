from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, OpenApiTypes, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from identidades import services
from shared.event_bus import ip_cliente
from identidades.models import MembresiaInstitucion
from identidades.serializers import (
    AltaMembresiaSerializer,
    DetalleErrorSerializer,
    HealthSerializer,
    MembresiaSerializer,
    MiPerfilSerializer,
    PerfilEnPlantelSerializer,
)

NO_AUTENTICADO = OpenApiResponse(DetalleErrorSerializer, "Falta el access, no es válido o fue revocado.")
SIN_PERMISO = OpenApiResponse(DetalleErrorSerializer, "No es un administrador escolar activo del plantel.")
SIN_STEP_UP = OpenApiResponse(
    DetalleErrorSerializer, "No es un administrador escolar activo del plantel, o falta `step_up: true`."
)
NO_ENCONTRADA = OpenApiResponse(DetalleErrorSerializer, "No existe en el plantel del token.")
DATOS_INVALIDOS = OpenApiResponse(OpenApiTypes.OBJECT, "Errores por campo: `{\"campo\": [\"mensaje\"]}`.")


@extend_schema(tags=["Infraestructura"], responses={200: HealthSerializer})
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class PaginacionMembresias(PageNumberPagination):
    page_size_query_param = "page_size"

    def __init__(self):
        self.page_size = settings.PAGINACION_TAMANO
        self.max_page_size = settings.PAGINACION_MAXIMO


class MembresiaListCreateView(GenericAPIView):
    serializer_class = MembresiaSerializer
    pagination_class = PaginacionMembresias
    queryset = MembresiaInstitucion.objects.none()

    @extend_schema(
        operation_id="listar_membresias",
        tags=["Membresías"],
        summary="Listar las membresías del plantel",
        parameters=[
            OpenApiParameter("rol", str, enum=MembresiaInstitucion.Rol.values),
            OpenApiParameter("estado", str, enum=MembresiaInstitucion.Estado.values),
        ],
        responses={
            200: MembresiaSerializer(many=True),
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: SIN_PERMISO,
            404: OpenApiResponse(DetalleErrorSerializer, "La página pedida no existe."),
        },
    )
    def get(self, request):
        filtros = {}
        for campo, validos in (
            ("rol", MembresiaInstitucion.Rol.values),
            ("estado", MembresiaInstitucion.Estado.values),
        ):
            valor = request.query_params.get(campo)
            if valor is None:
                continue
            if valor not in validos:
                raise ValidationError({campo: [f"Use uno de: {', '.join(validos)}."]})
            filtros[campo] = valor
        pagina = self.paginate_queryset(services.listar_membresias(request.user, **filtros))
        return self.get_paginated_response(MembresiaSerializer(services.con_perfiles(pagina), many=True).data)

    @extend_schema(
        operation_id="alta_membresia",
        tags=["Membresías"],
        summary="Dar de alta una membresía",
        description=(
            "Exige `step_up: true`. El plantel sale del token: un `institucion_id` en el cuerpo se ignora. "
            "La cuenta ya debe tener perfil y, para PADRE, la foto del documento. La jornada solo se envía "
            "para GUARDIA. Todavía no se comprueba que la puerta pertenezca al plantel."
        ),
        request=AltaMembresiaSerializer,
        responses={
            201: MembresiaSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: SIN_STEP_UP,
            409: OpenApiResponse(DetalleErrorSerializer, "La cuenta ya tiene ese rol, activo o inactivo."),
        },
    )
    def post(self, request):
        datos = AltaMembresiaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        membresia = services.alta_membresia(request.user, **datos.validated_data)
        return _responder(membresia, status.HTTP_201_CREATED)


class MembresiaDetailView(APIView):
    @extend_schema(
        operation_id="ver_membresia",
        tags=["Membresías"],
        summary="Ver una membresía del plantel",
        responses={200: MembresiaSerializer, 401: NO_AUTENTICADO, 403: SIN_PERMISO, 404: NO_ENCONTRADA},
    )
    def get(self, request, pk: int):
        return _responder(services.obtener_membresia(request.user, pk))


class MembresiaDesactivarView(APIView):
    @extend_schema(
        operation_id="desactivar_membresia",
        tags=["Membresías"],
        summary="Desactivar una membresía",
        description=(
            "Exige `step_up: true`. Al confirmar la baja avisa con `membresia.desactivada` en "
            "`auth.revocaciones` y `retiros.revocaciones`, para cerrar sus sesiones e invalidar sus pases, "
            "y en `audit.events`. Si RabbitMQ no responde, la baja se mantiene y el aviso de revocación "
            "se reintenta."
        ),
        request=None,
        responses={
            200: MembresiaSerializer,
            401: NO_AUTENTICADO,
            403: SIN_STEP_UP,
            404: NO_ENCONTRADA,
            409: OpenApiResponse(
                DetalleErrorSerializer, "Ya está inactiva, o es el último administrador escolar activo."
            ),
        },
    )
    def post(self, request, pk: int):
        return _responder(services.desactivar_membresia(request.user, pk, ip_origen=ip_cliente(request)))


class MembresiaReactivarView(APIView):
    @extend_schema(
        operation_id="reactivar_membresia",
        tags=["Membresías"],
        summary="Reactivar una membresía",
        description="Exige `step_up: true`. Conserva la puerta y la jornada que tenía.",
        request=None,
        responses={
            200: MembresiaSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: SIN_STEP_UP,
            404: NO_ENCONTRADA,
            409: OpenApiResponse(DetalleErrorSerializer, "Ya está activa."),
        },
    )
    def post(self, request, pk: int):
        return _responder(services.reactivar_membresia(request.user, pk))


class MiPerfilView(APIView):
    @extend_schema(
        operation_id="mi_perfil",
        tags=["Perfil"],
        summary="Ver mi perfil y mi membresía",
        description="Para cualquier rol. El guardia obtiene aquí su puerta y su jornada.",
        responses={
            200: MiPerfilSerializer,
            401: NO_AUTENTICADO,
            404: OpenApiResponse(DetalleErrorSerializer, "La cuenta no tiene perfil registrado."),
        },
    )
    def get(self, request):
        perfil = services.mi_perfil(request.user)
        if perfil is None:
            raise NotFound("La cuenta no tiene un perfil registrado.")
        return Response(MiPerfilSerializer(perfil).data)


class PerfilEnPlantelView(APIView):
    @extend_schema(
        operation_id="ver_perfil_en_plantel",
        tags=["Perfil"],
        summary="Ver un perfil y su membresía en el plantel",
        description=(
            "Para un administrador escolar activo; no exige `step_up`. `ms-estudiantes` la usa con el token "
            "de quien vincula a un padre, para comprobar que el perfil es un PADRE activo del plantel. "
            "Trae la membresía activa del plantel del token o, si no hay, la más reciente."
        ),
        responses={
            200: PerfilEnPlantelSerializer,
            401: NO_AUTENTICADO,
            403: SIN_PERMISO,
            404: OpenApiResponse(DetalleErrorSerializer, "No existe, o no tiene membresía en el plantel del token."),
        },
    )
    def get(self, request, pk: int):
        return Response(PerfilEnPlantelSerializer(services.perfil_en_plantel(request.user, pk)).data)


def _responder(membresia: MembresiaInstitucion, codigo: int = status.HTTP_200_OK) -> Response:
    services.con_perfiles([membresia])
    return Response(MembresiaSerializer(membresia).data, status=codigo)
