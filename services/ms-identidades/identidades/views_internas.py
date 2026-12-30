"""Rutas para otros microservicios. El gateway no debe publicarlas."""
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from identidades import internos
from identidades.authentication import TokenServicioInterno
from identidades.models import MembresiaInstitucion
from identidades.serializers import (
    BuscarMembresiasSerializer,
    ContextoSerializer,
    CrearPerfilSerializer,
    DetalleErrorSerializer,
    FotoPadreSerializer,
    MembresiaInternaSerializer,
    PadreEnPlantelConsultaSerializer,
    PadreInternoSerializer,
    PerfilCreadoSerializer,
    SustitucionSerializer,
    SustituirAdministradorSerializer,
)
from identidades.views import DATOS_INVALIDOS, PaginacionMembresias

SIN_TOKEN = OpenApiResponse(DetalleErrorSerializer, "Falta `X-Internal-Service-Token` o no es válido.")
SIN_PERFIL = OpenApiResponse(DetalleErrorSerializer, "La cuenta no tiene perfil registrado.")


class InternaView(APIView):
    # Reemplaza la autenticación por JWT: el token de una persona no abre estas rutas.
    authentication_classes = [TokenServicioInterno]


class ContextoView(InternaView):
    @extend_schema(
        operation_id="contexto_interno",
        tags=["Internos"],
        summary="Rol y plantel de una cuenta",
        description="Solo membresías activas. `ADMIN_SISTEMA` no tiene ninguna.",
        responses={200: ContextoSerializer, 401: SIN_TOKEN, 404: SIN_PERFIL},
    )
    def get(self, request, usuario_id: int):
        perfil, membresias = internos.contexto(usuario_id)
        return Response(ContextoSerializer({"perfil_id": perfil.pk, "membresias": membresias}).data)


class PadreInternoView(InternaView):
    @extend_schema(
        operation_id="padre_en_plantel_interno",
        tags=["Internos"],
        summary="Datos de un padre activo del plantel",
        description=(
            "Para `ms-cuidadores`, al crear el pase del propio padre (`es_titular`). Solo responde si el perfil "
            "tiene la membresía `PADRE` activa en `institucion_id`; si no, 404 sin decir por qué."
        ),
        parameters=[PadreEnPlantelConsultaSerializer],
        responses={
            200: PadreInternoSerializer,
            400: DATOS_INVALIDOS,
            401: SIN_TOKEN,
            404: OpenApiResponse(DetalleErrorSerializer, "El perfil no existe o no es padre activo de ese plantel."),
        },
    )
    def get(self, request, perfil_id: int):
        consulta = PadreEnPlantelConsultaSerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        perfil = internos.padre_en_plantel(perfil_id, consulta.validated_data["institucion_id"])
        return Response(PadreInternoSerializer(perfil).data)


class FotoPadreInternoView(InternaView):
    """La imagen va en claro: ningún intermediario debe guardarla."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        response["Pragma"] = "no-cache"
        return response

    @extend_schema(
        operation_id="foto_padre_interno",
        tags=["Internos"],
        summary="Foto del documento de un padre activo",
        description=(
            "Para `ms-retiros`, al validar el QR del propio padre. No amplía la ruta que usa `ms-cuidadores`. "
            "Solo responde si el perfil tiene la membresía `PADRE` activa en `institucion_id`; si no, 404 sin "
            "decir por qué. Devuelve la imagen descifrada solo en esta respuesta, sin teléfono, sin correo y "
            "sin la clave del objeto."
        ),
        parameters=[PadreEnPlantelConsultaSerializer],
        responses={
            200: FotoPadreSerializer,
            400: DATOS_INVALIDOS,
            401: SIN_TOKEN,
            404: OpenApiResponse(DetalleErrorSerializer, "El perfil no existe o no es padre activo de ese plantel."),
            422: OpenApiResponse(DetalleErrorSerializer, "No se pudo leer la foto del documento."),
            503: OpenApiResponse(DetalleErrorSerializer, "El servicio no está disponible. Intente de nuevo."),
        },
    )
    def get(self, request, perfil_id: int):
        consulta = PadreEnPlantelConsultaSerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        cuerpo = internos.foto_padre(perfil_id, consulta.validated_data["institucion_id"])
        return Response(FotoPadreSerializer(cuerpo).data)


class PerfilesView(InternaView):
    @extend_schema(
        operation_id="crear_perfil_interno",
        tags=["Internos"],
        summary="Crear el perfil de un administrador",
        description=(
            "Guarda el perfil y, para `ADMIN_ESCOLAR`, su membresía. `ADMIN_SISTEMA` va con "
            "`institucion_id: null`. Repetirla con los mismos datos devuelve el mismo perfil."
        ),
        request=CrearPerfilSerializer,
        responses={
            201: PerfilCreadoSerializer,
            400: DATOS_INVALIDOS,
            401: SIN_TOKEN,
            409: OpenApiResponse(
                DetalleErrorSerializer, "La cédula es de otra cuenta, o la cuenta ya tiene otra cédula u otro rol."
            ),
        },
    )
    def post(self, request):
        datos = CrearPerfilSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        perfil = internos.crear_perfil(**datos.validated_data)
        return Response({"perfil_id": perfil.pk}, status=status.HTTP_201_CREATED)


class PerfilView(InternaView):
    @extend_schema(
        operation_id="eliminar_perfil_interno",
        tags=["Internos"],
        summary="Deshacer el alta de un administrador",
        responses={
            204: None,
            401: SIN_TOKEN,
            404: SIN_PERFIL,
            409: OpenApiResponse(DetalleErrorSerializer, "La cuenta es de un padre, guardia o cuidador."),
        },
    )
    def delete(self, request, usuario_id: int):
        internos.eliminar_perfil(usuario_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MembresiasInternasView(GenericAPIView):
    """Para `ms-auth`: filtra las cuentas por rol o plantel (`GET /api/v1/auth/cuentas/`)."""

    authentication_classes = [TokenServicioInterno]
    serializer_class = MembresiaInternaSerializer
    pagination_class = PaginacionMembresias
    queryset = MembresiaInstitucion.objects.none()

    @extend_schema(
        operation_id="buscar_membresias_interno",
        tags=["Internos"],
        summary="Buscar membresías por rol, plantel, estado o cuentas",
        description="Todos los filtros son opcionales y se combinan. Sin datos personales.",
        parameters=[BuscarMembresiasSerializer, OpenApiParameter("page", int), OpenApiParameter("page_size", int)],
        responses={
            200: MembresiaInternaSerializer(many=True),
            400: DATOS_INVALIDOS,
            401: SIN_TOKEN,
            404: OpenApiResponse(DetalleErrorSerializer, "La página pedida no existe."),
        },
    )
    def get(self, request):
        # Un filtro vacío (`?rol=`) no se ignora: devolvería todo a quien quiso filtrar.
        vacios = {
            campo: ["No puede estar vacío."] for campo, valor in request.query_params.items() if not valor.strip()
        }
        if vacios:
            raise ValidationError(vacios)
        filtros = BuscarMembresiasSerializer(data=request.query_params)
        filtros.is_valid(raise_exception=True)
        datos = dict(filtros.validated_data)
        if "usuario_id" in datos:
            datos["usuario_ids"] = datos.pop("usuario_id")
        pagina = self.paginate_queryset(internos.buscar_membresias(**datos))
        return self.get_paginated_response(MembresiaInternaSerializer(pagina, many=True).data)


class SustituirAdministradorView(InternaView):
    @extend_schema(
        operation_id="sustituir_administrador_interno",
        tags=["Internos"],
        summary="Sustituir a un administrador escolar",
        description=(
            "En una sola transacción activa al nuevo (crea o reactiva su membresía) y da de baja al anterior, "
            "con los mismos avisos que `desactivar/`: `ms-auth` cierra sus sesiones. Lo pide `ms-auth` para "
            "el `ADMIN_SISTEMA`, que ya exigió `step_up`."
        ),
        request=SustituirAdministradorSerializer,
        responses={
            200: SustitucionSerializer,
            400: DATOS_INVALIDOS,
            401: SIN_TOKEN,
            404: OpenApiResponse(DetalleErrorSerializer, "La cuenta nueva no tiene perfil."),
            409: OpenApiResponse(
                DetalleErrorSerializer,
                "El anterior no es administrador activo del plantel, el nuevo tiene otro rol activo o es un "
                "`ADMIN_SISTEMA`, o son la misma cuenta.",
            ),
        },
    )
    def post(self, request):
        datos = SustituirAdministradorSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        nueva, anterior = internos.sustituir_administrador(**datos.validated_data)
        return Response(SustitucionSerializer({"nueva": nueva, "anterior": anterior}).data)
