import logging

from django.conf import settings
from django.db import connection
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema
from redis import RedisError
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from retiros import emision, puertos, registro, validacion
from retiros.almacen import ObjetoAusente, almacen
from retiros.consumo import AutorizacionNegada, PaseConsumido, PaseInvalido, PaseVencido, PuertaEquivocada
from retiros.models import Retiro
from retiros.puertos import ServicioNoDisponible
from retiros.registro import SolicitudInvalida
from retiros.serializers import (
    AbrirSesionSerializer,
    CodigoDinamicoSerializer,
    CodigoEstaticoSerializer,
    DetalleErrorSerializer,
    EmitirEstaticoSerializer,
    HealthSerializer,
    PaginaRetirosSerializer,
    RegistrarSerializer,
    RegistroSerializer,
    RetiroSerializer,
    ValidacionSerializer,
    ValidarSerializer,
)
from shared.drf_jwt import obtener_institucion_id_usuario
from shared.event_bus import ip_cliente
from shared.fotos_documento import FotoDocumentoInvalidaError
from shared.jwt_auth import RolePermission

logger = logging.getLogger(__name__)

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


class SoloGuardia(BasePermission):
    """DRF la instancia sin argumentos. El mensaje queda en español, en `detalle`."""

    message = "Esta acción requiere el rol GUARDIA."

    def has_permission(self, request, view) -> bool:
        return getattr(request.user, "rol", None) == "GUARDIA"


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
            "`PADRE` con su propio pase, o `CUIDADOR_FIJO`. No pide `step_up`. La sesión NORMAL se abre desde la "
            "hora de apertura del plantel y vence a la hora de salida más la holgura. La ANTICIPADA solo se genera "
            "antes de la salida y dura los minutos que configuró el plantel. Abrir otra cierra la anterior. Con "
            "varias autorizaciones, un solo código sirve para los hermanos; si una se revoca, muere entero y se "
            "puede abrir otra sesión con las demás."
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
            ip_origen=ip_cliente(request),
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
            request.user,
            deps=puertos.conectar(request.auth),
            ip_origen=ip_cliente(request),
            **datos.validated_data,
        )
        return Response(
            CodigoEstaticoSerializer(codigo).data,
            status=status.HTTP_201_CREATED if codigo.creado else status.HTTP_200_OK,
        )


class ValidarView(APIView):
    """La respuesta lleva fotos descifradas: ningún intermediario debe guardarla."""

    permission_classes = [IsAuthenticated, SoloGuardia]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        response["Pragma"] = "no-cache"
        return response

    @extend_schema(
        operation_id="validar_pase",
        tags=["Pases"],
        summary="Validar un QR en la puerta y mostrar a quién se entrega",
        description=(
            "Solo `GUARDIA`, en su puerta y dentro de su jornada. No pide `step_up` y no registra el retiro. "
            "El QR normal y el del temporal se aceptan desde el margen previo a la salida hasta la salida más "
            "la holgura. Uno presentado antes se rechaza sin consumirlo y sin contar para las alertas. "
            "La salida anticipada se acepta mientras su sesión siga vigente. Si una dependencia no responde, "
            "no se autoriza el retiro. La foto de quien retira, también la del padre, sale solo en esta respuesta."
        ),
        request=ValidarSerializer,
        responses={
            200: ValidacionSerializer,
            400: DATOS_INVALIDOS,
            403: OpenApiResponse(
                DetalleErrorSerializer,
                "No es guardia, está fuera de su jornada, la puerta no es la suya o la autorización no permite retirar.",
            ),
            404: OpenApiResponse(DetalleErrorSerializer, "El código no es válido."),
            409: OpenApiResponse(
                DetalleErrorSerializer, "Todavía no es hora, el código ya se usó o ya no está vigente."
            ),
            401: ERRORES[401],
            503: OpenApiResponse(
                DetalleErrorSerializer, "Una dependencia no responde. No se autorizó el retiro."
            ),
        },
    )
    def post(self, request):
        datos = ValidarSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        try:
            resultado = validacion.validar(
                request.user,
                datos.validated_data["token"],
                puerta_id=datos.validated_data["puerta_id"],
                deps=puertos.conectar(request.auth),
                ip_origen=ip_cliente(request),
            )
        except PaseInvalido as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except (PaseConsumido, PaseVencido) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (PuertaEquivocada, AutorizacionNegada) as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except (ServicioNoDisponible, RedisError) as exc:
            logger.error(
                "Dependencia no disponible al validar: %s",
                exc if isinstance(exc, ServicioNoDisponible) else "Redis",
            )
            return Response(
                {"detalle": "No se pudo comprobar el pase. No se autorizó el retiro."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(ValidacionSerializer(resultado).data)


class _SinCache(APIView):
    """La evidencia y su lista no se guardan en ningún intermediario."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        response["Pragma"] = "no-cache"
        return response


class _PaginacionRetiros(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


def _plantel_o_403(request):
    institucion_id = obtener_institucion_id_usuario(request.user)
    if institucion_id is None:
        return None
    return institucion_id


def _dependencia_no_responde(mensaje: str) -> Response:
    return Response({"detalle": mensaje}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


class RetirosView(_SinCache):
    """POST confirma la entrega. GET lista sin la foto."""

    parser_classes = [MultiPartParser]

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated(), SoloGuardia()]
        return [IsAuthenticated(), RolePermission("PADRE", "ADMIN_ESCOLAR")()]

    @extend_schema(
        operation_id="registrar_retiro",
        tags=["Retiros"],
        summary="Registrar la entrega y guardar una foto cifrada",
        description=(
            "Solo `GUARDIA`, en su puerta y dentro de su jornada. El código tiene que haberse consumido hoy. "
            "Una foto para toda la confirmación; cada estudiante entregado queda con su propio objeto cifrado. "
            "Quien no va en `estudiante_ids` no tiene fila y puede salir ese día con otro pase. Repetir el mismo "
            "conjunto devuelve las mismas filas y no sube otra foto. La respuesta no trae la imagen ni la clave."
        ),
        request=RegistrarSerializer,
        responses={
            201: RegistroSerializer,
            200: RegistroSerializer,
            400: DATOS_INVALIDOS,
            403: OpenApiResponse(
                DetalleErrorSerializer,
                "No es guardia, está fuera de su jornada, la puerta no es la suya o la autorización ya no permite retirar.",
            ),
            404: OpenApiResponse(DetalleErrorSerializer, "El código no es válido."),
            409: OpenApiResponse(
                DetalleErrorSerializer,
                "El código no se consumió hoy, el pase ya tiene otra entrega o el estudiante ya salió hoy.",
            ),
            401: ERRORES[401],
            503: OpenApiResponse(
                DetalleErrorSerializer, "Una dependencia no responde. No se registró el retiro."
            ),
        },
    )
    def post(self, request):
        datos = RegistrarSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        try:
            resultado = registro.registrar(
                request.user,
                datos.validated_data["token"],
                puerta_id=datos.validated_data["puerta_id"],
                estudiante_ids=datos.validated_data["estudiante_ids"],
                foto=datos.validated_data["foto"].read(),
                deps=puertos.conectar(request.auth),
                almacen=almacen(),
                ip_origen=ip_cliente(request),
            )
        except SolicitudInvalida as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except FotoDocumentoInvalidaError as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (ServicioNoDisponible, RedisError) as exc:
            logger.error(
                "Dependencia no disponible al registrar: %s",
                exc if isinstance(exc, ServicioNoDisponible) else "Redis",
            )
            return _dependencia_no_responde("No se pudo comprobar el pase. No se registró el retiro.")
        cuerpo = RegistroSerializer(resultado).data
        return Response(cuerpo, status=status.HTTP_201_CREATED if resultado.creado else status.HTTP_200_OK)

    @extend_schema(
        operation_id="listar_retiros",
        tags=["Retiros"],
        summary="Listar entregas del plantel, sin la foto",
        description=(
            "`PADRE` con vínculo vigente, o `ADMIN_ESCOLAR` de ese plantel. No incluye la imagen ni la clave "
            "del objeto. `GUARDIA` y `ADMIN_SISTEMA` no leen esta lista."
        ),
        responses={
            200: PaginaRetirosSerializer,
            401: ERRORES[401],
            403: OpenApiResponse(DetalleErrorSerializer, "El rol no puede ver las entregas."),
            503: OpenApiResponse(
                DetalleErrorSerializer, "No se pudo comprobar el vínculo. No se entregó la lista."
            ),
        },
    )
    def get(self, request):
        institucion_id = _plantel_o_403(request)
        if institucion_id is None:
            return Response({"detalle": "No puede ver las entregas."}, status=status.HTTP_403_FORBIDDEN)
        consulta = Retiro.objects.filter(institucion_id=institucion_id)
        if request.user.rol == "PADRE":
            try:
                ids = puertos.conectar(request.auth).estudiantes.vinculados(institucion_id)
            except (ServicioNoDisponible, RedisError) as exc:
                logger.error(
                    "Dependencia no disponible al listar retiros: %s",
                    exc if isinstance(exc, ServicioNoDisponible) else "Redis",
                )
                return _dependencia_no_responde("No se pudo comprobar el vínculo. No se entregó la lista.")
            consulta = consulta.filter(estudiante_id__in=ids)
        paginador = _PaginacionRetiros()
        pagina = paginador.paginate_queryset(consulta.order_by("-fecha_hora", "-id"), request, view=self)
        return paginador.get_paginated_response(RetiroSerializer(pagina, many=True).data)


class EvidenciaView(_SinCache):
    permission_classes = [IsAuthenticated, RolePermission("PADRE", "ADMIN_ESCOLAR")]

    @extend_schema(
        operation_id="leer_evidencia_retiro",
        tags=["Retiros"],
        summary="Descargar la foto de una entrega",
        description=(
            "El padre con vínculo vigente o el admin escolar del plantel. La imagen sale descifrada y no se "
            "puede cachear. El guardia y el admin de sistema reciben 403. Si el plazo ya venció, 404."
        ),
        responses={
            (200, "image/png"): OpenApiResponse(response=OpenApiTypes.BINARY, description="PNG o JPEG descifrado."),
            (200, "image/jpeg"): OpenApiResponse(response=OpenApiTypes.BINARY, description="PNG o JPEG descifrado."),
            401: ERRORES[401],
            403: OpenApiResponse(DetalleErrorSerializer, "El rol, o el vínculo, no permite ver la evidencia."),
            404: OpenApiResponse(DetalleErrorSerializer, "No existe, es de otro plantel o ya se purgó."),
            503: OpenApiResponse(
                DetalleErrorSerializer, "No se pudo comprobar el acceso o leer la evidencia."
            ),
        },
    )
    def get(self, request, pk: int):
        institucion_id = _plantel_o_403(request)
        if institucion_id is None:
            return Response({"detalle": "No puede ver la evidencia."}, status=status.HTTP_403_FORBIDDEN)
        fila = Retiro.objects.filter(pk=pk, institucion_id=institucion_id).first()
        if fila is None:
            return Response({"detalle": "El retiro no existe."}, status=status.HTTP_404_NOT_FOUND)
        if request.user.rol == "PADRE":
            try:
                puede = puertos.conectar(request.auth).estudiantes.puede_ver_estudiante(
                    institucion_id=institucion_id, estudiante_id=fila.estudiante_id
                )
            except (ServicioNoDisponible, RedisError) as exc:
                logger.error(
                    "Dependencia no disponible al leer la evidencia del retiro %s: %s",
                    fila.pk,
                    type(exc).__name__,
                )
                return _dependencia_no_responde("No se pudo comprobar el acceso. No se entregó la evidencia.")
            if not puede:
                return Response(
                    {"detalle": "No tiene un vínculo vigente con este estudiante."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        if not fila.foto_entrega_key:
            return Response(
                {"detalle": "La evidencia ya no está disponible."}, status=status.HTTP_404_NOT_FOUND
            )
        try:
            claro, mime = registro.leer_imagen(almacen().obtener(fila.foto_entrega_key))
        except ObjetoAusente:
            return Response(
                {"detalle": "La evidencia ya no está disponible."}, status=status.HTTP_404_NOT_FOUND
            )
        except (FotoDocumentoInvalidaError, ServicioNoDisponible) as exc:
            logger.error("No se pudo leer la evidencia del retiro %s: %s", fila.pk, type(exc).__name__)
            return _dependencia_no_responde("No se pudo leer la evidencia.")
        respuesta = HttpResponse(claro, content_type=mime)
        respuesta["X-Content-Type-Options"] = "nosniff"
        return respuesta
