from django.conf import settings
from django.db import connection
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from shared.event_bus import ErrorPublicacionEvento, ip_cliente
from instituciones.authentication import TokenServicioInterno
from instituciones.models import Curso, Institucion, Puerta
from instituciones.permissions import (
    EsAdminEscolar,
    EsAdminSistema,
    EsInstitucionActiva,
    EsMiembroInstitucion,
    RolValidoPermission,
    obtener_institucion_id_usuario,
    obtener_usuario_id,
)
from instituciones.serializers import (
    AccionSinCuerpoSerializer,
    CursoSerializer,
    DetalleErrorSerializer,
    HealthSerializer,
    InstitucionSerializer,
    MiInstitucionUpdateSerializer,
    MotivoObligatorioSerializer,
    NombreInstitucionInternoSerializer,
    RetencionInstitucionInternoSerializer,
    PuertaSerializer,
    RegistroInstitucionSerializer,
)
from instituciones.services import (
    CAMPOS_STEP_UP,
    ConflictoInstitucionError,
    EstadoInstitucionInvalidoError,
    ProvisionadorCuentaError,
    actualizar_mi_institucion,
    aprobar_institucion,
    eliminar_curso,
    eliminar_puerta,
    guardar_curso,
    guardar_puerta,
    obtener_curso_de_institucion,
    reactivar_institucion,
    rechazar_institucion,
    registrar_institucion,
    suspender_institucion,
)
from shared.jwt_auth import RequiereReautenticacion


@extend_schema(tags=["Infraestructura"], responses={200: HealthSerializer})
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class InstitucionListCreateView(APIView):
    """GET: lista instituciones (ADMIN_SISTEMA). POST: postulación pública de institución."""

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), EsAdminSistema()]
        return [AllowAny()]

    @extend_schema(
        tags=["Instituciones"],
        parameters=[
            OpenApiParameter(
                name="estado",
                type=str,
                required=False,
                description="Filtra por estado (PENDIENTE, ACTIVA, SUSPENDIDA, RECHAZADA).",
            ),
        ],
        responses={200: InstitucionSerializer(many=True)},
    )
    def get(self, request):
        queryset = Institucion.objects.all().order_by("id")
        estado = request.query_params.get("estado")
        if estado:
            queryset = queryset.filter(estado=estado)
        return Response(InstitucionSerializer(queryset, many=True).data)

    @extend_schema(
        tags=["Instituciones"],
        request=RegistroInstitucionSerializer,
        responses={
            201: InstitucionSerializer,
            400: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    @method_decorator(sensitive_variables("request"))
    def post(self, request):
        serializer = RegistroInstitucionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor_id = obtener_usuario_id(request.user) if getattr(request.user, "is_authenticated", False) else None
        try:
            institucion = registrar_institucion(
                serializer.validated_data,
                actor_id=actor_id,
                ip_origen=ip_cliente(request),
            )
        except ConflictoInstitucionError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ProvisionadorCuentaError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InstitucionSerializer(institucion).data, status=status.HTTP_201_CREATED)


class InstitucionesPendientesView(APIView):
    """Bandeja de postulaciones pendientes para ADMIN_SISTEMA."""

    permission_classes = [IsAuthenticated, EsAdminSistema]

    @extend_schema(tags=["Instituciones"], responses={200: InstitucionSerializer(many=True)})
    def get(self, request):
        pendientes = Institucion.objects.filter(estado=Institucion.Estado.PENDIENTE).order_by("id")
        return Response(InstitucionSerializer(pendientes, many=True).data)


class InstitucionDetailView(APIView):
    """Consulta una institución específica (ADMIN_SISTEMA o miembro de esa misma institución activa)."""

    permission_classes = [IsAuthenticated, RolValidoPermission]

    @extend_schema(
        tags=["Instituciones"],
        responses={200: InstitucionSerializer, 403: DetalleErrorSerializer, 404: DetalleErrorSerializer},
    )
    def get(self, request, pk: int):
        if request.user.rol != "ADMIN_SISTEMA":
            institucion_jwt = obtener_institucion_id_usuario(request.user)
            if institucion_jwt != pk:
                return Response(
                    {"detalle": "No tiene permisos para consultar otra institución."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        try:
            institucion = Institucion.objects.get(pk=pk)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        if request.user.rol != "ADMIN_SISTEMA" and institucion.estado != Institucion.Estado.ACTIVA:
            return Response(
                {"detalle": "La institución no se encuentra activa."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(InstitucionSerializer(institucion).data)


class AprobarInstitucionView(APIView):
    permission_classes = [IsAuthenticated, EsAdminSistema, RequiereReautenticacion]

    @extend_schema(
        tags=["Instituciones"],
        request=AccionSinCuerpoSerializer,
        responses={
            200: InstitucionSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request, pk: int):
        try:
            institucion = Institucion.objects.get(pk=pk)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        actor_id = obtener_usuario_id(request.user)
        try:
            institucion = aprobar_institucion(
                institucion,
                actor_id=actor_id,
                ip_origen=ip_cliente(request),
            )
        except EstadoInstitucionInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (ProvisionadorCuentaError, ErrorPublicacionEvento) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InstitucionSerializer(institucion).data)


class RechazarInstitucionView(APIView):
    permission_classes = [IsAuthenticated, EsAdminSistema, RequiereReautenticacion]

    @extend_schema(
        tags=["Instituciones"],
        request=MotivoObligatorioSerializer,
        responses={
            200: InstitucionSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request, pk: int):
        serializer = MotivoObligatorioSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            institucion = Institucion.objects.get(pk=pk)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        try:
            institucion = rechazar_institucion(
                institucion,
                actor_id=obtener_usuario_id(request.user),
                motivo=serializer.validated_data["motivo"],
                ip_origen=ip_cliente(request),
            )
        except EstadoInstitucionInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (ProvisionadorCuentaError, ErrorPublicacionEvento) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InstitucionSerializer(institucion).data)


class SuspenderInstitucionView(APIView):
    permission_classes = [IsAuthenticated, EsAdminSistema, RequiereReautenticacion]

    @extend_schema(
        tags=["Instituciones"],
        request=MotivoObligatorioSerializer,
        responses={
            200: InstitucionSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request, pk: int):
        serializer = MotivoObligatorioSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            institucion = Institucion.objects.get(pk=pk)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        try:
            institucion = suspender_institucion(
                institucion,
                actor_id=obtener_usuario_id(request.user),
                motivo=serializer.validated_data["motivo"],
                ip_origen=ip_cliente(request),
            )
        except EstadoInstitucionInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ErrorPublicacionEvento as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InstitucionSerializer(institucion).data)


class ReactivarInstitucionView(APIView):
    permission_classes = [IsAuthenticated, EsAdminSistema, RequiereReautenticacion]

    @extend_schema(
        tags=["Instituciones"],
        request=AccionSinCuerpoSerializer,
        responses={
            200: InstitucionSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def post(self, request, pk: int):
        try:
            institucion = Institucion.objects.get(pk=pk)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        try:
            institucion = reactivar_institucion(
                institucion,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except EstadoInstitucionInvalidoError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ErrorPublicacionEvento as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InstitucionSerializer(institucion).data)


class MiInstitucionView(APIView):
    """Consulta y actualización de la propia institución según el institucion_id del JWT."""

    CAMPOS_STEP_UP = CAMPOS_STEP_UP

    def get_permissions(self):
        if self.request.method == "PATCH":
            return [IsAuthenticated(), EsAdminEscolar(), EsInstitucionActiva()]
        return [IsAuthenticated(), EsMiembroInstitucion(), EsInstitucionActiva()]

    @extend_schema(
        tags=["Instituciones"],
        responses={
            200: InstitucionSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
        },
    )
    def get(self, request):
        institucion_id = obtener_institucion_id_usuario(request.user)
        try:
            institucion = Institucion.objects.get(pk=institucion_id)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        return Response(InstitucionSerializer(institucion).data)

    @extend_schema(
        tags=["Instituciones"],
        request=MiInstitucionUpdateSerializer,
        responses={
            200: InstitucionSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
            503: DetalleErrorSerializer,
        },
    )
    def patch(self, request):
        if hasattr(request.data, "keys") and self.CAMPOS_STEP_UP.intersection(request.data.keys()):
            if not getattr(request.user, "step_up", False):
                return Response(
                    {"detalle": "Modificar retención, holgura o parámetros de horario del QR exige reautenticación (step_up)."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        institucion_id = obtener_institucion_id_usuario(request.user)
        try:
            institucion = Institucion.objects.get(pk=institucion_id)
        except Institucion.DoesNotExist:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)

        serializer = MiInstitucionUpdateSerializer(institucion, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            institucion = actualizar_mi_institucion(
                institucion,
                serializer.validated_data,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoInstitucionError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ErrorPublicacionEvento as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InstitucionSerializer(institucion).data)


class CursoListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated(), EsAdminEscolar(), EsInstitucionActiva()]
        return [IsAuthenticated(), EsMiembroInstitucion(), EsInstitucionActiva()]

    @extend_schema(
        tags=["Cursos"],
        parameters=[
            OpenApiParameter(name="activo", type=bool, required=False, description="Filtra por estado activo."),
        ],
        responses={200: CursoSerializer(many=True), 403: DetalleErrorSerializer},
    )
    def get(self, request):
        institucion_id = obtener_institucion_id_usuario(request.user)
        queryset = Curso.objects.filter(institucion_id=institucion_id).order_by("id")
        activo = request.query_params.get("activo")
        if activo is not None:
            if activo.lower() == "true":
                queryset = queryset.filter(activo=True)
            elif activo.lower() == "false":
                queryset = queryset.filter(activo=False)
        return Response(CursoSerializer(queryset, many=True).data)

    @extend_schema(
        tags=["Cursos"],
        request=CursoSerializer,
        responses={
            201: CursoSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
        },
    )
    def post(self, request):
        serializer = CursoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        institucion_id = obtener_institucion_id_usuario(request.user)
        try:
            curso = guardar_curso(
                institucion_id,
                serializer.validated_data,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoInstitucionError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(CursoSerializer(curso).data, status=status.HTTP_201_CREATED)


class CursoDetailView(APIView):
    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), EsMiembroInstitucion(), EsInstitucionActiva()]
        return [IsAuthenticated(), EsAdminEscolar(), EsInstitucionActiva()]

    def _obtener(self, request, pk: int) -> Curso:
        return obtener_curso_de_institucion(obtener_institucion_id_usuario(request.user), pk)

    @extend_schema(
        tags=["Cursos"],
        description=(
            "Consulta un curso acotado al institucion_id del JWT. "
            "Todo consumidor debe filtrar siempre por (institucion_id, id) y nunca solo por clave primaria."
        ),
        responses={200: CursoSerializer, 403: DetalleErrorSerializer, 404: DetalleErrorSerializer},
    )
    def get(self, request, pk: int):
        try:
            curso = self._obtener(request, pk)
        except Curso.DoesNotExist:
            return Response({"detalle": "El curso no existe."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CursoSerializer(curso).data)

    @extend_schema(
        tags=["Cursos"],
        request=CursoSerializer,
        responses={
            200: CursoSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
        },
    )
    def patch(self, request, pk: int):
        try:
            curso = self._obtener(request, pk)
        except Curso.DoesNotExist:
            return Response({"detalle": "El curso no existe."}, status=status.HTTP_404_NOT_FOUND)
        serializer = CursoSerializer(curso, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            curso = guardar_curso(
                obtener_institucion_id_usuario(request.user),
                serializer.validated_data,
                curso=curso,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoInstitucionError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(CursoSerializer(curso).data)

    @extend_schema(
        tags=["Cursos"],
        description="Desactiva lógicamente el curso (activo=false) para preservar integridad referencial con ms-estudiantes.",
        responses={204: None, 403: DetalleErrorSerializer, 404: DetalleErrorSerializer},
    )
    def delete(self, request, pk: int):
        try:
            curso = self._obtener(request, pk)
        except Curso.DoesNotExist:
            return Response({"detalle": "El curso no existe."}, status=status.HTTP_404_NOT_FOUND)
        eliminar_curso(
            curso,
            actor_id=obtener_usuario_id(request.user),
            ip_origen=ip_cliente(request),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class PuertaListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated(), EsAdminEscolar(), EsInstitucionActiva()]
        return [IsAuthenticated(), EsMiembroInstitucion(), EsInstitucionActiva()]

    @extend_schema(
        tags=["Puertas"],
        parameters=[
            OpenApiParameter(name="activa", type=bool, required=False, description="Filtra por estado activo."),
        ],
        responses={200: PuertaSerializer(many=True), 403: DetalleErrorSerializer},
    )
    def get(self, request):
        institucion_id = obtener_institucion_id_usuario(request.user)
        queryset = Puerta.objects.filter(institucion_id=institucion_id).order_by("id")
        activa = request.query_params.get("activa")
        if activa is not None:
            if activa.lower() == "true":
                queryset = queryset.filter(activa=True)
            elif activa.lower() == "false":
                queryset = queryset.filter(activa=False)
        return Response(PuertaSerializer(queryset, many=True).data)

    @extend_schema(
        tags=["Puertas"],
        request=PuertaSerializer,
        responses={
            201: PuertaSerializer,
            400: DetalleErrorSerializer,
            403: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
        },
    )
    def post(self, request):
        serializer = PuertaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        institucion_id = obtener_institucion_id_usuario(request.user)
        try:
            puerta = guardar_puerta(
                institucion_id,
                serializer.validated_data,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoInstitucionError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(PuertaSerializer(puerta).data, status=status.HTTP_201_CREATED)


class PuertaDetailView(APIView):
    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), EsMiembroInstitucion(), EsInstitucionActiva()]
        return [IsAuthenticated(), EsAdminEscolar(), EsInstitucionActiva()]

    def _obtener(self, request, pk: int) -> Puerta:
        return Puerta.objects.get(pk=pk, institucion_id=obtener_institucion_id_usuario(request.user))

    @extend_schema(
        tags=["Puertas"],
        responses={200: PuertaSerializer, 403: DetalleErrorSerializer, 404: DetalleErrorSerializer},
    )
    def get(self, request, pk: int):
        try:
            puerta = self._obtener(request, pk)
        except Puerta.DoesNotExist:
            return Response({"detalle": "La puerta no existe."}, status=status.HTTP_404_NOT_FOUND)
        return Response(PuertaSerializer(puerta).data)

    @extend_schema(
        tags=["Puertas"],
        request=PuertaSerializer,
        responses={
            200: PuertaSerializer,
            403: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
            409: DetalleErrorSerializer,
        },
    )
    def patch(self, request, pk: int):
        try:
            puerta = self._obtener(request, pk)
        except Puerta.DoesNotExist:
            return Response({"detalle": "La puerta no existe."}, status=status.HTTP_404_NOT_FOUND)
        serializer = PuertaSerializer(puerta, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            puerta = guardar_puerta(
                obtener_institucion_id_usuario(request.user),
                serializer.validated_data,
                puerta=puerta,
                actor_id=obtener_usuario_id(request.user),
                ip_origen=ip_cliente(request),
            )
        except ConflictoInstitucionError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(PuertaSerializer(puerta).data)

    @extend_schema(
        tags=["Puertas"],
        description="Desactiva lógicamente la puerta (activa=false) para preservar integridad referencial con otros servicios.",
        responses={204: None, 403: DetalleErrorSerializer, 404: DetalleErrorSerializer},
    )
    def delete(self, request, pk: int):
        try:
            puerta = self._obtener(request, pk)
        except Puerta.DoesNotExist:
            return Response({"detalle": "La puerta no existe."}, status=status.HTTP_404_NOT_FOUND)
        eliminar_puerta(
            puerta,
            actor_id=obtener_usuario_id(request.user),
            ip_origen=ip_cliente(request),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class NombreInstitucionInternoView(APIView):
    """Consulta interna del nombre del plantel para validación FIA_SOS.1 desde ms-auth."""

    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Internos"],
        responses={
            200: NombreInstitucionInternoSerializer,
            401: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
        },
    )
    def get(self, request, pk: int):
        nombre = Institucion.objects.filter(pk=pk).values_list("nombre", flat=True).first()
        if nombre is None:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"nombre": nombre})


class RetencionInstitucionInternoView(APIView):
    """Días de retención y zona del plantel, para el job que borra la evidencia de entrega."""

    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Internos"],
        responses={
            200: RetencionInstitucionInternoSerializer,
            401: DetalleErrorSerializer,
            404: DetalleErrorSerializer,
        },
    )
    def get(self, request, pk: int):
        fila = (
            Institucion.objects.filter(pk=pk)
            .values_list("retencion_foto_entrega_dias", "zona_horaria")
            .first()
        )
        if fila is None:
            return Response({"detalle": "La institución no existe."}, status=status.HTTP_404_NOT_FOUND)
        dias, zona = fila
        return Response({"retencion_foto_entrega_dias": dias, "zona_horaria": zona})
