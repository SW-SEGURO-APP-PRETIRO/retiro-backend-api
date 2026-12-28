from django.conf import settings
from django.db import connection
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import GenericAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from estudiantes.cuidadores_client import CuidadoresServicioError, TitularConflictoError
from estudiantes.fotos import MAX_FOTO_BYTES, FotoDocumentoInvalidaError
from estudiantes.identidades_client import IdentidadesServicioError, PadrePerfilInvalidoError
from estudiantes.instituciones_client import CursoInvalidoError, InstitucionesServicioError
from estudiantes.models import Estudiante, RelacionPadreEstudiante
from estudiantes.permissions import (
    EsAdminEscolar,
    EsAdminEscolarOPadre,
    InstitucionActivaPermission,
    obtener_institucion_id_usuario,
    obtener_perfil_id,
    obtener_usuario_id,
)
from estudiantes.serializers import (
    CrearRelacionPadreEstudianteSerializer,
    DetalleErrorSerializer,
    EstudianteSerializer,
    FotoDocumentoUploadSerializer,
    HealthSerializer,
    RelacionPadreEstudianteSerializer,
)
from estudiantes.services import (
    ConflictoEstudianteError,
    NoEncontradoError,
    actualizar_estudiante,
    cargar_foto_estudiante,
    crear_estudiante,
    crear_relacion_padre_estudiante,
    eliminar_foto_estudiante,
    estudiantes_sin_representante,
    filtrar_estudiantes,
    obtener_foto_estudiante_descifrada,
    revocar_relacion_padre_estudiante,
)
from estudiantes.storage import ObjectStorageError
from estudiantes.uploads import LimitedMultiPartParser
from shared.event_bus import ErrorPublicacionEvento, ip_cliente
from shared.jwt_auth import RequiereReautenticacion


@extend_schema(tags=["Infraestructura"], responses={200: HealthSerializer})
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class PaginacionEstudiantes(PageNumberPagination):
    page_size_query_param = "page_size"

    def __init__(self) -> None:
        self.page_size = int(getattr(settings, "ESTUDIANTES_PAGE_SIZE", 20))
        self.max_page_size = int(getattr(settings, "ESTUDIANTES_MAX_PAGE_SIZE", 100))


class EstudianteListCreateView(GenericAPIView):
    serializer_class = EstudianteSerializer
    pagination_class = PaginacionEstudiantes
    queryset = Estudiante.objects.none()

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated(), EsAdminEscolar(), InstitucionActivaPermission()]
        return [IsAuthenticated(), EsAdminEscolarOPadre(), InstitucionActivaPermission()]

    @extend_schema(
        tags=["Estudiantes"],
        parameters=[
            OpenApiParameter(name="q", type=str, required=False, description="Búsqueda en nombres, apellidos o cédula."),
            OpenApiParameter(name="estado", type=str, required=False, description="ACTIVO o INACTIVO."),
            OpenApiParameter(name="curso_id", type=int, required=False, description="Filtra por ID de curso."),
        ],
        responses={
            200: EstudianteSerializer(many=True),
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def get(self, request):
        institucion_id = obtener_institucion_id_usuario(request.user)
        queryset = Estudiante.objects.filter(institucion_id=institucion_id)

        if request.user.rol == "PADRE":
            perfil_id = obtener_perfil_id(request)
            queryset = queryset.filter(
                relaciones__institucion_id=institucion_id,
                relaciones__padre_perfil_id=perfil_id,
                relaciones__vigente=True,
            ).distinct()

        curso_param = request.query_params.get("curso_id")
        if curso_param is not None and not (str(curso_param).isascii() and str(curso_param).isdigit()):
            return Response({"detalle": "curso_id debe ser un entero positivo."}, status=status.HTTP_400_BAD_REQUEST)

        queryset = filtrar_estudiantes(queryset, request.query_params).order_by("apellidos", "nombres", "id")
        pagina = self.paginate_queryset(queryset)
        return self.get_paginated_response(EstudianteSerializer(pagina, many=True).data)

    @extend_schema(
        tags=["Estudiantes"],
        request=EstudianteSerializer,
        responses={
            201: EstudianteSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request):
        if hasattr(request.data, "get") and request.data.get("estado") == Estudiante.Estado.INACTIVO:
            if not getattr(request.user, "step_up", False):
                return Response(
                    {"detalle": "Crear o dejar a un estudiante inactivo exige reautenticación (step_up)."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        serializer = EstudianteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            estudiante = crear_estudiante(
                obtener_institucion_id_usuario(request.user),
                serializer.validated_data,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
                auth_token=getattr(request, "auth", None),
            )
        except CursoInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ConflictoEstudianteError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (InstitucionesServicioError, ErrorPublicacionEvento) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(EstudianteSerializer(estudiante).data, status=status.HTTP_201_CREATED)


class EstudiantesSinRepresentanteView(GenericAPIView):
    serializer_class = EstudianteSerializer
    pagination_class = PaginacionEstudiantes
    queryset = Estudiante.objects.none()
    permission_classes = [IsAuthenticated, EsAdminEscolar, InstitucionActivaPermission]

    @extend_schema(
        tags=["Estudiantes"],
        responses={
            200: EstudianteSerializer(many=True),
            403: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def get(self, request):
        institucion_id = obtener_institucion_id_usuario(request.user)
        queryset = estudiantes_sin_representante(institucion_id)
        pagina = self.paginate_queryset(queryset)
        return self.get_paginated_response(EstudianteSerializer(pagina, many=True).data)


class EstudianteDetailView(APIView):
    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), EsAdminEscolarOPadre(), InstitucionActivaPermission()]
        return [IsAuthenticated(), EsAdminEscolar(), InstitucionActivaPermission()]

    def _obtener(self, request, pk: int) -> Estudiante:
        return Estudiante.objects.get(pk=pk, institucion_id=obtener_institucion_id_usuario(request.user))

    @extend_schema(
        tags=["Estudiantes"],
        responses={
            200: EstudianteSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def get(self, request, pk: int):
        try:
            estudiante = self._obtener(request, pk)
        except Estudiante.DoesNotExist:
            return Response({"detalle": "El estudiante no existe."}, status=status.HTTP_404_NOT_FOUND)

        if request.user.rol == "PADRE":
            perfil_id = obtener_perfil_id(request)
            tiene_vinculo = RelacionPadreEstudiante.objects.filter(
                institucion_id=estudiante.institucion_id,
                padre_perfil_id=perfil_id,
                estudiante=estudiante,
                vigente=True,
            ).exists()
            if not tiene_vinculo:
                return Response(
                    {"detalle": "No tiene un vínculo vigente con este estudiante."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        return Response(EstudianteSerializer(estudiante).data)

    @extend_schema(
        tags=["Estudiantes"],
        request=EstudianteSerializer,
        responses={
            200: EstudianteSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def patch(self, request, pk: int):
        if hasattr(request.data, "get") and request.data.get("estado") == Estudiante.Estado.INACTIVO:
            if not getattr(request.user, "step_up", False):
                return Response(
                    {"detalle": "Inactivar a un estudiante exige reautenticación (step_up)."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        try:
            estudiante = self._obtener(request, pk)
        except Estudiante.DoesNotExist:
            return Response({"detalle": "El estudiante no existe."}, status=status.HTTP_404_NOT_FOUND)

        serializer = EstudianteSerializer(estudiante, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            estudiante = actualizar_estudiante(
                estudiante,
                serializer.validated_data,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
                auth_token=getattr(request, "auth", None),
            )
        except CursoInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ConflictoEstudianteError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (ObjectStorageError, InstitucionesServicioError, ErrorPublicacionEvento) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(EstudianteSerializer(estudiante).data)


class EstudianteFotoDocumentoView(APIView):
    parser_classes = [LimitedMultiPartParser, FormParser]

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), EsAdminEscolarOPadre(), InstitucionActivaPermission()]
        if self.request.method == "DELETE":
            return [
                IsAuthenticated(),
                EsAdminEscolar(),
                InstitucionActivaPermission(),
                RequiereReautenticacion(),
            ]
        return [IsAuthenticated(), EsAdminEscolar(), InstitucionActivaPermission()]

    def _obtener(self, request, pk: int) -> Estudiante:
        return Estudiante.objects.get(pk=pk, institucion_id=obtener_institucion_id_usuario(request.user))

    @extend_schema(
        tags=["Fotos de Documento"],
        request={"multipart/form-data": FotoDocumentoUploadSerializer},
        responses={
            200: EstudianteSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            413: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def put(self, request, pk: int):
        try:
            estudiante = self._obtener(request, pk)
        except Estudiante.DoesNotExist:
            return Response({"detalle": "El estudiante no existe."}, status=status.HTTP_404_NOT_FOUND)

        archivo = request.FILES.get("foto") or request.FILES.get("archivo")
        if archivo is None:
            return Response(
                {"detalle": "Debe enviar el archivo de imagen en el campo 'foto'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if archivo.size is None or archivo.size <= 0:
            return Response(
                {"detalle": "El archivo de imagen está vacío."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if archivo.size > MAX_FOTO_BYTES:
            return Response(
                {"detalle": f"El archivo supera el tamaño máximo permitido de {MAX_FOTO_BYTES} bytes."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        raw_bytes = archivo.read(MAX_FOTO_BYTES + 1)
        if len(raw_bytes) > MAX_FOTO_BYTES:
            return Response(
                {"detalle": f"El archivo supera el tamaño máximo permitido de {MAX_FOTO_BYTES} bytes."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        try:
            estudiante = cargar_foto_estudiante(
                estudiante,
                raw_bytes,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except FotoDocumentoInvalidaError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ConflictoEstudianteError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ObjectStorageError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response(EstudianteSerializer(estudiante).data)

    @extend_schema(
        tags=["Fotos de Documento"],
        responses={
            (200, "image/png"): OpenApiResponse(response=OpenApiTypes.BINARY, description="Imagen PNG/JPEG descifrada."),
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def get(self, request, pk: int):
        try:
            estudiante = self._obtener(request, pk)
        except Estudiante.DoesNotExist:
            return Response({"detalle": "El estudiante no existe."}, status=status.HTTP_404_NOT_FOUND)

        if request.user.rol == "PADRE":
            perfil_id = obtener_perfil_id(request)
            tiene_vinculo = RelacionPadreEstudiante.objects.filter(
                institucion_id=estudiante.institucion_id,
                padre_perfil_id=perfil_id,
                estudiante=estudiante,
                vigente=True,
            ).exists()
            if not tiene_vinculo:
                return Response(
                    {"detalle": "No tiene un vínculo vigente con este estudiante."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        try:
            img_bytes, mime_type = obtener_foto_estudiante_descifrada(estudiante)
        except NoEncontradoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except (FotoDocumentoInvalidaError, ObjectStorageError) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        response = HttpResponse(img_bytes, content_type=mime_type)
        response["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
        response["Pragma"] = "no-cache"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(
        tags=["Fotos de Documento"],
        responses={
            204: None,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def delete(self, request, pk: int):
        try:
            estudiante = self._obtener(request, pk)
        except Estudiante.DoesNotExist:
            return Response({"detalle": "El estudiante no existe."}, status=status.HTTP_404_NOT_FOUND)

        try:
            eliminar_foto_estudiante(
                estudiante,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except NoEncontradoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except (ObjectStorageError, ErrorPublicacionEvento) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RelacionListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated(), EsAdminEscolar(), InstitucionActivaPermission()]
        return [IsAuthenticated(), EsAdminEscolarOPadre(), InstitucionActivaPermission()]

    @extend_schema(
        tags=["Vínculos Padre-Estudiante"],
        parameters=[
            OpenApiParameter(name="estudiante_id", type=int, required=False, description="Filtra por estudiante."),
            OpenApiParameter(name="padre_perfil_id", type=int, required=False, description="Filtra por perfil del padre."),
            OpenApiParameter(name="vigente", type=bool, required=False, description="Filtra por vigencia."),
        ],
        responses={
            200: RelacionPadreEstudianteSerializer(many=True),
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def get(self, request):
        institucion_id = obtener_institucion_id_usuario(request.user)
        queryset = RelacionPadreEstudiante.objects.filter(institucion_id=institucion_id).order_by("id")

        if request.user.rol == "PADRE":
            queryset = queryset.filter(padre_perfil_id=obtener_perfil_id(request), vigente=True)
        else:
            vigente = request.query_params.get("vigente")
            if vigente is not None:
                if vigente.lower() == "true":
                    queryset = queryset.filter(vigente=True)
                elif vigente.lower() == "false":
                    queryset = queryset.filter(vigente=False)

            padre_param = request.query_params.get("padre_perfil_id")
            if padre_param is not None:
                if not (str(padre_param).isascii() and str(padre_param).isdigit()):
                    return Response({"detalle": "padre_perfil_id debe ser entero."}, status=status.HTTP_400_BAD_REQUEST)
                queryset = queryset.filter(padre_perfil_id=int(padre_param))

        est_param = request.query_params.get("estudiante_id")
        if est_param is not None:
            if not (str(est_param).isascii() and str(est_param).isdigit()):
                return Response({"detalle": "estudiante_id debe ser entero."}, status=status.HTTP_400_BAD_REQUEST)
            queryset = queryset.filter(estudiante_id=int(est_param))

        return Response(RelacionPadreEstudianteSerializer(queryset, many=True).data)

    @extend_schema(
        tags=["Vínculos Padre-Estudiante"],
        request=CrearRelacionPadreEstudianteSerializer,
        responses={
            201: RelacionPadreEstudianteSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request):
        serializer = CrearRelacionPadreEstudianteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            relacion = crear_relacion_padre_estudiante(
                obtener_institucion_id_usuario(request.user),
                padre_perfil_id=serializer.validated_data["padre_perfil_id"],
                estudiante_id=serializer.validated_data["estudiante_id"],
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
                auth_token=getattr(request, "auth", None),
            )
        except PadrePerfilInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except NoEncontradoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except (ConflictoEstudianteError, TitularConflictoError) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (IdentidadesServicioError, CuidadoresServicioError) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(RelacionPadreEstudianteSerializer(relacion).data, status=status.HTTP_201_CREATED)


class RelacionDetailView(APIView):
    def get_permissions(self):
        if self.request.method == "DELETE":
            return [
                IsAuthenticated(),
                EsAdminEscolar(),
                InstitucionActivaPermission(),
                RequiereReautenticacion(),
            ]
        return [IsAuthenticated(), EsAdminEscolarOPadre(), InstitucionActivaPermission()]

    def _obtener(self, request, pk: int) -> RelacionPadreEstudiante:
        return RelacionPadreEstudiante.objects.get(
            pk=pk,
            institucion_id=obtener_institucion_id_usuario(request.user),
        )

    @extend_schema(
        tags=["Vínculos Padre-Estudiante"],
        responses={
            200: RelacionPadreEstudianteSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def get(self, request, pk: int):
        try:
            relacion = self._obtener(request, pk)
        except RelacionPadreEstudiante.DoesNotExist:
            return Response({"detalle": "El vínculo no existe."}, status=status.HTTP_404_NOT_FOUND)
        if request.user.rol == "PADRE":
            if relacion.padre_perfil_id != obtener_perfil_id(request) or not relacion.vigente:
                return Response(
                    {"detalle": "No tiene permisos sobre este vínculo."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        return Response(RelacionPadreEstudianteSerializer(relacion).data)

    @extend_schema(
        tags=["Vínculos Padre-Estudiante"],
        responses={
            204: None,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def delete(self, request, pk: int):
        try:
            relacion = self._obtener(request, pk)
        except RelacionPadreEstudiante.DoesNotExist:
            return Response({"detalle": "El vínculo no existe."}, status=status.HTTP_404_NOT_FOUND)
        try:
            revocar_relacion_padre_estudiante(
                relacion,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoEstudianteError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ErrorPublicacionEvento as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RelacionRevocarView(APIView):
    permission_classes = [
        IsAuthenticated,
        EsAdminEscolar,
        InstitucionActivaPermission,
        RequiereReautenticacion,
    ]

    @extend_schema(
        tags=["Vínculos Padre-Estudiante"],
        request=None,
        responses={
            200: RelacionPadreEstudianteSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request, pk: int):
        try:
            relacion = RelacionPadreEstudiante.objects.get(
                pk=pk,
                institucion_id=obtener_institucion_id_usuario(request.user),
            )
        except RelacionPadreEstudiante.DoesNotExist:
            return Response({"detalle": "El vínculo no existe."}, status=status.HTTP_404_NOT_FOUND)
        try:
            relacion = revocar_relacion_padre_estudiante(
                relacion,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoEstudianteError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ErrorPublicacionEvento as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(RelacionPadreEstudianteSerializer(relacion).data)
