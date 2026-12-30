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

from cuidadores import autorizaciones, bloqueos, conflictos, puertos, services
from cuidadores.authentication import TokenServicioInterno
from cuidadores.models import AutorizacionCuidador, PersonaBloqueada, PropuestaFijo
from cuidadores.serializers import (
    AutorizacionDetalleSerializer,
    AutorizacionSerializer,
    BloqueoSerializer,
    ConflictoDetalleSerializer,
    ConflictoResueltoSerializer,
    ConflictoSerializer,
    ConsultaVerificacionSerializer,
    DetalleErrorSerializer,
    FichaPuertaSerializer,
    FiltrosBloqueoSerializer,
    FiltrosSerializer,
    HealthSerializer,
    RechazoSerializer,
    ResolverConflictoSerializer,
    SolicitudFijoSerializer,
    TemporalSerializer,
    TitularSerializer,
    VerificacionSerializer,
)
from shared.event_bus import ip_cliente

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
        datos = AutorizacionSerializer(
            self.paginate_queryset(consulta), many=True, context={"actor": request.user}
        ).data
        return self.get_paginated_response(datos)


class SolicitudFijoView(APIView):
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="solicitar_fijo",
        tags=["Autorizaciones"],
        summary="Solicitar la autorización de un cuidador fijo",
        description=(
            "Solo `PADRE`, con `step_up: true`, representante vigente del estudiante según ms-estudiantes. "
            "Queda `PENDIENTE` y no ocupa cupo. Los datos los revisa el colegio."
        ),
        request={"multipart/form-data": SolicitudFijoSerializer},
        responses={
            201: AutorizacionDetalleSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: PADRE_SIN_PERMISO,
            409: OpenApiResponse(
                DetalleErrorSerializer,
                "Ya tiene una solicitud o autorización para el estudiante, o la persona está bloqueada.",
            ),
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
        return _responder(request, autorizacion, status.HTTP_201_CREATED)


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
            409: OpenApiResponse(
                DetalleErrorSerializer, "Ya hay 5 autorizaciones vigentes, o la persona está bloqueada."
            ),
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
        return _responder(request, autorizacion, status.HTTP_201_CREATED)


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
        return _responder(request, autorizaciones.obtener(request.user, pk))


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
                DetalleErrorSerializer,
                "Ya fue resuelta, no hay cupo, la persona está bloqueada, sus datos están en conflicto "
                "o la firma no es válida. También si quedó aprobada, pero el correo o la cédula del fijo ya "
                "pertenecen a otra cuenta.",
            ),
            503: OpenApiResponse(DetalleErrorSerializer, "Quedó aprobada, pero no se pudo crear la cuenta del fijo."),
        },
    )
    def post(self, request, pk: int):
        return _responder(request, autorizaciones.aprobar(request.user, pk, cuentas=puertos.cuentas(request.auth)))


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
            request, autorizaciones.rechazar(request.user, pk, motivo=datos.validated_data["motivo_rechazo"])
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
        return _responder(request, autorizaciones.revocar(request.user, pk, vinculos=puertos.vinculos(request.auth)))


class TitularInternoView(APIView):
    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="autorizar_titular",
        tags=["Internos"],
        summary="Crear el pase del propio padre al quedar vigente su vínculo",
        description=(
            "Solo para ms-estudiantes, con `X-Internal-Service-Token`, cuando el vínculo del padre queda vigente. "
            "Crea el cuidador `es_titular` y su autorización aprobada, fuera del cupo y sin otra cuenta. La cédula "
            "y los nombres se leen de ms-identidades, nunca del cuerpo. Repetir la llamada devuelve el mismo pase."
        ),
        request=TitularSerializer,
        responses={
            200: AutorizacionDetalleSerializer,
            400: DATOS_INVALIDOS,
            401: OpenApiResponse(DetalleErrorSerializer, "Falta el token de servicio o no es válido."),
            409: OpenApiResponse(
                DetalleErrorSerializer,
                "El perfil no es padre activo del plantel en ms-identidades, o está bloqueado para ese estudiante.",
            ),
            503: OpenApiResponse(DetalleErrorSerializer, "ms-identidades no respondió: se puede reintentar."),
        },
    )
    def post(self, request):
        datos = TitularSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        padre = puertos.padres().datos_padre(
            institucion_id=datos.validated_data["institucion_id"], perfil_id=datos.validated_data["perfil_id"]
        )
        if padre is None:
            raise autorizaciones.ConflictoAutorizacion("El perfil no es un padre activo de este plantel.")
        return _responder(request, autorizaciones.autorizar_titular(**datos.validated_data, **padre))


class VerificacionInternaView(APIView):
    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="verificar_autorizacion",
        tags=["Internos"],
        summary="Comprobar si una autorización permite retirar hoy",
        description=(
            "Para ms-retiros, antes de emitir, validar o confirmar, con `X-Internal-Service-Token`. "
            "`puede_retirar` solo es verdadero si está aprobada, sin vencer, con la firma correcta y la "
            "persona no está bloqueada para ese estudiante. Ante cualquier error, ms-retiros debe denegar. "
            "`solicitada_por_perfil_id` es el perfil del padre que la pidió."
        ),
        parameters=[ConsultaVerificacionSerializer],
        responses={
            200: VerificacionSerializer,
            400: DATOS_INVALIDOS,
            401: OpenApiResponse(DetalleErrorSerializer, "Falta el token de servicio o no es válido."),
            404: OpenApiResponse(DetalleErrorSerializer, "No existe en ese plantel."),
        },
    )
    def get(self, request, pk: int):
        consulta = ConsultaVerificacionSerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        institucion_id = consulta.validated_data["institucion_id"]
        resultado = autorizaciones.verificar(institucion_id=institucion_id, autorizacion_id=pk)
        return Response(VerificacionSerializer(resultado).data)


class FichaInternaView(APIView):
    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="ficha_de_quien_retira",
        tags=["Internos"],
        summary="Nombres, cédula y foto de quien retira, para la puerta",
        description=(
            "Para ms-retiros, con `X-Internal-Service-Token`. No incluye teléfono ni correo. "
            "El titular no lleva foto en esta ficha: la puerta la pide a ms-identidades. "
            "Si la firma no cuadra, se responde 409 y la puerta debe negar el retiro."
        ),
        parameters=[ConsultaVerificacionSerializer],
        responses={
            200: FichaPuertaSerializer,
            400: DATOS_INVALIDOS,
            401: OpenApiResponse(DetalleErrorSerializer, "Falta el token de servicio o no es válido."),
            404: OpenApiResponse(DetalleErrorSerializer, "No existe en ese plantel."),
            409: OpenApiResponse(DetalleErrorSerializer, "La autorización no supera la comprobación de integridad."),
            503: OpenApiResponse(DetalleErrorSerializer, "No se pudo leer la foto del documento."),
        },
    )
    def get(self, request, pk: int):
        consulta = ConsultaVerificacionSerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        resultado = autorizaciones.ficha_puerta(
            institucion_id=consulta.validated_data["institucion_id"], autorizacion_id=pk
        )
        return Response(FichaPuertaSerializer(resultado).data)


BLOQUEO_NO_ENCONTRADO = OpenApiResponse(DetalleErrorSerializer, "No existe en el plantel.")
SOLO_COLEGIO = OpenApiResponse(DetalleErrorSerializer, "Solo `ADMIN_ESCOLAR`; al modificar, con `step_up: true`.")


class BloqueoListView(GenericAPIView):
    serializer_class = BloqueoSerializer
    pagination_class = PaginacionAutorizaciones
    queryset = PersonaBloqueada.objects.none()

    @extend_schema(
        operation_id="listar_bloqueos",
        tags=["Personas bloqueadas"],
        summary="Listar personas bloqueadas del plantel, de la más reciente a la más antigua",
        parameters=[FiltrosBloqueoSerializer],
        responses={200: BloqueoSerializer(many=True), 400: DATOS_INVALIDOS, 401: NO_AUTENTICADO, 403: SOLO_COLEGIO},
    )
    def get(self, request):
        filtros = FiltrosBloqueoSerializer(data=request.query_params)
        filtros.is_valid(raise_exception=True)
        condiciones = {k: v for k, v in filtros.validated_data.items() if v is not None}
        consulta = bloqueos.visibles(request.user).filter(**condiciones).order_by("-pk")
        return self.get_paginated_response(BloqueoSerializer(self.paginate_queryset(consulta), many=True).data)

    @extend_schema(
        operation_id="bloquear_persona",
        tags=["Personas bloqueadas"],
        summary="Impedir que una persona retire a un estudiante",
        description=(
            "Solo `ADMIN_ESCOLAR`, con `step_up: true`. Desde ese momento no se puede autorizar a esa cédula "
            "para ese estudiante, y la verificación de ms-retiros la deniega aunque tenga una autorización "
            "aprobada. Las autorizaciones no cambian de estado."
        ),
        request=BloqueoSerializer,
        responses={
            201: BloqueoSerializer,
            400: DATOS_INVALIDOS,
            401: NO_AUTENTICADO,
            403: SOLO_COLEGIO,
            409: OpenApiResponse(DetalleErrorSerializer, "Ya está bloqueada para ese estudiante."),
        },
    )
    def post(self, request):
        datos = BloqueoSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        bloqueo = bloqueos.bloquear(request.user, ip_origen=ip_cliente(request), **datos.validated_data)
        return Response(BloqueoSerializer(bloqueo).data, status=status.HTTP_201_CREATED)


class BloqueoDetailView(APIView):
    @extend_schema(
        operation_id="ver_bloqueo",
        tags=["Personas bloqueadas"],
        summary="Ver una persona bloqueada",
        responses={200: BloqueoSerializer, 401: NO_AUTENTICADO, 403: SOLO_COLEGIO, 404: BLOQUEO_NO_ENCONTRADO},
    )
    def get(self, request, pk: int):
        return Response(BloqueoSerializer(bloqueos.obtener(request.user, pk)).data)


class BloqueoLevantarView(APIView):
    @extend_schema(
        operation_id="levantar_bloqueo",
        tags=["Personas bloqueadas"],
        summary="Levantar el bloqueo",
        description="Solo `ADMIN_ESCOLAR`, con `step_up: true`. La fila queda como historial, inactiva.",
        request=None,
        responses={
            200: BloqueoSerializer,
            401: NO_AUTENTICADO,
            403: SOLO_COLEGIO,
            404: BLOQUEO_NO_ENCONTRADO,
            409: OpenApiResponse(DetalleErrorSerializer, "Ya estaba levantado."),
        },
    )
    def post(self, request, pk: int):
        bloqueo = bloqueos.levantar(request.user, pk, ip_origen=ip_cliente(request))
        return Response(BloqueoSerializer(bloqueo).data)


CONFLICTO_NO_ENCONTRADO = OpenApiResponse(
    DetalleErrorSerializer, "No hay un conflicto abierto con ese id en el plantel."
)
RUTAS_CONFLICTO = {401: NO_AUTENTICADO, 403: SIN_STEP_UP}


class ConflictoListView(GenericAPIView):
    serializer_class = ConflictoSerializer
    pagination_class = PaginacionAutorizaciones
    queryset = PropuestaFijo.objects.none()

    @extend_schema(
        operation_id="listar_conflictos",
        tags=["Conflictos"],
        summary="Listar los fijos registrados con datos distintos, del más reciente al más antiguo",
        description="Solo `ADMIN_ESCOLAR`. Un padre pudo registrar la cédula de otra persona con un correo propio.",
        responses={200: ConflictoSerializer(many=True), **RUTAS_CONFLICTO},
    )
    def get(self, request):
        consulta = conflictos.visibles(request.user).order_by("-pk")
        return self.get_paginated_response(ConflictoSerializer(self.paginate_queryset(consulta), many=True).data)


class ConflictoDetailView(APIView):
    @extend_schema(
        operation_id="ver_conflicto",
        tags=["Conflictos"],
        summary="Ver un conflicto, con los dos correos",
        responses={200: ConflictoDetalleSerializer, 404: CONFLICTO_NO_ENCONTRADO, **RUTAS_CONFLICTO},
    )
    def get(self, request, pk: int):
        return Response(ConflictoDetalleSerializer(conflictos.obtener(request.user, pk)).data)


class ConflictoResolverView(APIView):
    @extend_schema(
        operation_id="resolver_conflicto",
        tags=["Conflictos"],
        summary="Decidir qué datos del fijo son los correctos",
        description=(
            "Solo `ADMIN_ESCOLAR`, con `step_up: true`, después de verificar la identidad y el correo con la "
            "persona. No use un contacto que solo aparezca en las solicitudes en duda. Al aceptar, los datos "
            "propuestos reemplazan a los registrados y las solicitudes que usaban los anteriores no se "
            "pueden aprobar. Queda en auditoría."
        ),
        request=ResolverConflictoSerializer,
        responses={
            200: ConflictoResueltoSerializer,
            400: DATOS_INVALIDOS,
            404: CONFLICTO_NO_ENCONTRADO,
            409: OpenApiResponse(DetalleErrorSerializer, "El fijo ya tiene cuenta y no se pueden aceptar otros datos."),
            **RUTAS_CONFLICTO,
        },
    )
    def post(self, request, pk: int):
        datos = ResolverConflictoSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        propuesta = services.resolver_conflicto(
            request.user, pk, almacen=puertos.almacen(), ip_origen=ip_cliente(request), **datos.validated_data
        )
        return Response(ConflictoResueltoSerializer(propuesta).data)


def _responder(request, autorizacion: AutorizacionCuidador, codigo: int = status.HTTP_200_OK) -> Response:
    return Response(AutorizacionDetalleSerializer(autorizacion, context={"actor": request.user}).data, status=codigo)
