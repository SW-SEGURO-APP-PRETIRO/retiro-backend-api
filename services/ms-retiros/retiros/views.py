from django.conf import settings
from django.db import connection
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from retiros import emision, puertos
from retiros.serializers import (
    AbrirSesionSerializer,
    CodigoDinamicoSerializer,
    CodigoEstaticoSerializer,
    DetalleErrorSerializer,
    EmitirEstaticoSerializer,
    HealthSerializer,
)
from shared.jwt_auth import RolePermission

ERRORES = {
    401: OpenApiResponse(DetalleErrorSerializer, "Falta el access, no es válido o fue revocado."),
    403: OpenApiResponse(
        DetalleErrorSerializer,
        "El rol no emite este código, la autorización no está vigente o el plantel no está activo.",
    ),
    503: OpenApiResponse(DetalleErrorSerializer, "Una dependencia no responde. No se emitió nada."),
}
DATOS_INVALIDOS = OpenApiResponse(OpenApiTypes.OBJECT, "Errores por campo: `{\"campo\": [\"mensaje\"]}`.")
AJENA = OpenApiResponse(DetalleErrorSerializer, "No existe, o es de otra persona u otro plantel.")


@extend_schema(tags=["Infraestructura"], responses={200: HealthSerializer})
@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class CodigoView(APIView):
    """La respuesta lleva el código en claro: ningún intermediario debe guardarla."""

    permission_classes = [IsAuthenticated, RolePermission("PADRE", "CUIDADOR_FIJO")]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response


class SesionView(CodigoView):
    @extend_schema(
        operation_id="abrir_sesion_salida",
        tags=["Pases"],
        summary="Abrir la sesión de salida y recibir el primer QR dinámico",
        description=(
            "`PADRE` con su propio pase, o `CUIDADOR_FIJO`. No pide `step_up`. La sesión NORMAL vence a la hora de "
            "salida más la holgura; la ANTICIPADA, a los 20 minutos. Abrir otra cierra la anterior. Con varias "
            "autorizaciones, un solo código sirve para los hermanos; si una se revoca, muere entero y se puede abrir "
            "otra sesión con las demás."
        ),
        request=AbrirSesionSerializer,
        responses={
            201: CodigoDinamicoSerializer,
            400: DATOS_INVALIDOS,
            404: AJENA,
            409: OpenApiResponse(
                DetalleErrorSerializer,
                "Fuera del horario de esa modalidad, o los estudiantes no son del mismo padre o no salen a la "
                "misma hora.",
            ),
            **ERRORES,
        },
    )
    def post(self, request):
        datos = AbrirSesionSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        codigo = emision.abrir_sesion(
            request.user,
            autorizacion_ids=datos.validated_data["autorizacion_ids"],
            modalidad=datos.validated_data["modalidad"],
            deps=puertos.conectar(request.auth),
        )
        return Response(CodigoDinamicoSerializer(codigo).data, status=status.HTTP_201_CREATED)


class RotarView(CodigoView):
    @extend_schema(
        operation_id="rotar_codigo",
        tags=["Pases"],
        summary="Pedir el siguiente código de la sesión, cada 30 segundos",
        description="Vuelve a comprobar la autorización. El código anterior deja de valer al entregar el nuevo.",
        request=None,
        responses={
            200: CodigoDinamicoSerializer,
            404: AJENA,
            409: OpenApiResponse(DetalleErrorSerializer, "La sesión terminó, o el pase fue alterado."),
            **ERRORES,
        },
    )
    def post(self, request, pk: int):
        codigo = emision.rotar(request.user, pk, deps=puertos.conectar(request.auth))
        return Response(CodigoDinamicoSerializer(codigo).data)


class EstaticoView(CodigoView):
    permission_classes = [IsAuthenticated, RolePermission("PADRE")]

    @extend_schema(
        operation_id="emitir_codigo_estatico",
        tags=["Pases"],
        summary="Emitir o volver a mostrar el QR estático de un temporal",
        description=(
            "Solo el `PADRE` que lo autorizó. No pide `step_up`. La primera vez crea el código (201); después "
            "devuelve el mismo (200). Sirve cada día del rango hasta la hora de salida más la holgura."
        ),
        request=EmitirEstaticoSerializer,
        responses={
            200: CodigoEstaticoSerializer,
            201: CodigoEstaticoSerializer,
            400: DATOS_INVALIDOS,
            404: AJENA,
            409: OpenApiResponse(
                DetalleErrorSerializer,
                "El rango terminó, el pase fue alterado o ya no hay copia del código para mostrarlo.",
            ),
            **ERRORES,
        },
    )
    def post(self, request):
        datos = EmitirEstaticoSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        codigo = emision.emitir_estatico(
            request.user, deps=puertos.conectar(request.auth), **datos.validated_data
        )
        return Response(
            CodigoEstaticoSerializer(codigo).data,
            status=status.HTTP_201_CREATED if codigo.creado else status.HTTP_200_OK,
        )
