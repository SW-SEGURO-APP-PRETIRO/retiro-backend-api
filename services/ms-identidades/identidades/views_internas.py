"""Rutas para otros microservicios. El gateway no debe publicarlas."""
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from identidades import internos
from identidades.authentication import TokenServicioInterno
from identidades.serializers import (
    ContextoSerializer,
    CrearPerfilSerializer,
    DetalleErrorSerializer,
    PerfilCreadoSerializer,
)
from identidades.views import DATOS_INVALIDOS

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
