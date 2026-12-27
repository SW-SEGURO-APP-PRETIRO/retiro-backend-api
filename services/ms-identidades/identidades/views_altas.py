"""Alta de padre, guardia, administrador adicional y cuidador fijo por el administrador escolar.

BE-1.8, BE-1.9 y, para el cuidador fijo, BE-2.4: esa alta la pide `ms-cuidadores` al aprobarlo.
"""
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from identidades import altas, services
from identidades.serializers import ID_MAXIMO, DetalleErrorSerializer, DiasSemanaField, MembresiaSerializer
from identidades.views import DATOS_INVALIDOS, NO_AUTENTICADO, SIN_STEP_UP
from shared.event_bus import ip_cliente
from shared.fotos_documento import MAX_FOTO_BYTES
from shared.validadores import validar_cedula_ec

ENVIADA = "ENVIADA"


class DatosPersonaSerializer(serializers.Serializer):
    """El plantel sale del token. `institucion_id`, `rol` o `usuario_id` en el cuerpo se ignoran."""

    correo = serializers.EmailField(max_length=254, help_text="Ahí llega la clave temporal. No se guarda aquí.")
    cedula = serializers.CharField(max_length=10, validators=[validar_cedula_ec])
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    telefono = serializers.CharField(max_length=15, allow_blank=True, required=False, default="")


@extend_schema_field(OpenApiTypes.BINARY)
class ArchivoBinarioField(serializers.FileField):
    """El contrato lo publica como `format: binary` y no como una URL."""


class AltaPadreSerializer(DatosPersonaSerializer):
    foto_documento = ArchivoBinarioField(
        help_text="Foto del documento que el padre entrega en el colegio. PNG o JPEG, hasta 5 MB y 200 px por lado."
    )

    def validate_foto_documento(self, archivo):
        if archivo.size > MAX_FOTO_BYTES:
            raise serializers.ValidationError(f"Supera el máximo de {MAX_FOTO_BYTES} bytes.")
        return archivo


class AltaGuardiaSerializer(DatosPersonaSerializer):
    puerta_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)
    hora_inicio = serializers.TimeField()
    hora_fin = serializers.TimeField(help_text="Posterior a hora_inicio, el mismo día.")
    dias_semana = DiasSemanaField(min_length=1, max_length=7, help_text="1 es lunes y 7 es domingo, sin repetir.")


class AltaConCuentaSerializer(MembresiaSerializer):
    clave_temporal = serializers.ChoiceField(
        choices=[ENVIADA, altas.CUENTA_ACTIVA],
        read_only=True,
        help_text=(
            "La clave sale solo por correo: nunca aparece en la respuesta. `CUENTA_ACTIVA`: solo en el alta del "
            "cuidador fijo repetida cuando su cuenta ya estaba activa; no se envió otra clave."
        ),
    )

    class Meta(MembresiaSerializer.Meta):
        fields = [*MembresiaSerializer.Meta.fields, "clave_temporal"]
        read_only_fields = fields


RESPUESTAS = {
    201: OpenApiResponse(AltaConCuentaSerializer, "Cuenta, perfil y membresía creados; la clave salió por correo."),
    200: OpenApiResponse(
        AltaConCuentaSerializer,
        "La misma alta ya estaba guardada con la cuenta pendiente: se reenvió la clave. En el cuidador fijo, también "
        "si la cuenta ya estaba activa: entonces no se envía clave (`clave_temporal: CUENTA_ACTIVA`).",
    ),
    400: DATOS_INVALIDOS,
    401: NO_AUTENTICADO,
    403: SIN_STEP_UP,
    409: OpenApiResponse(
        DetalleErrorSerializer,
        "El correo ya tiene una cuenta, la cédula ya está registrada o la cuenta ya tiene un rol activo.",
    ),
    503: OpenApiResponse(
        DetalleErrorSerializer,
        "Falta ms-auth, MinIO o la llave de cifrado. Si el alta quedó guardada sin enviar la clave, "
        "repetir la misma alta la envía.",
    ),
}
DESCRIPCION = (
    "Exige `step_up: true`. Crea la cuenta en `ms-auth`, guarda perfil y membresía en el plantel del token "
    "y pide a `ms-auth` que envíe la clave temporal por correo. En el primer ingreso la cuenta debe cambiarla "
    "y enrolar TOTP. "
)


class AltaPadreView(APIView):
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="alta_padre",
        tags=["Altas"],
        summary="Dar de alta a un padre",
        description=DESCRIPCION + "La foto del documento es obligatoria y se guarda cifrada.",
        request={"multipart/form-data": AltaPadreSerializer},
        responses=RESPUESTAS,
    )
    def post(self, request):
        datos = AltaPadreSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        campos = dict(datos.validated_data)
        foto = campos.pop("foto_documento").read()
        membresia, creada = altas.alta_padre(request.user, foto_documento=foto, ip_origen=ip_cliente(request), **campos)
        return _responder(membresia, creada)


class AltaGuardiaView(APIView):
    @extend_schema(
        operation_id="alta_guardia",
        tags=["Altas"],
        summary="Dar de alta a un guardia con su puerta y jornada",
        description=DESCRIPCION + (
            "La jornada es un solo tramo. Todavía no se comprueba que la puerta sea del plantel."
        ),
        request=AltaGuardiaSerializer,
        responses=RESPUESTAS,
    )
    def post(self, request):
        datos = AltaGuardiaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        membresia, creada = altas.alta_guardia(request.user, ip_origen=ip_cliente(request), **datos.validated_data)
        return _responder(membresia, creada)


class AltaAdministradorView(APIView):
    @extend_schema(
        operation_id="alta_administrador",
        tags=["Altas"],
        summary="Dar de alta a otro administrador escolar del plantel",
        description=DESCRIPCION + (
            "El plantel es el del token: no se abre una postulación nueva. Sin foto ni jornada."
        ),
        request=DatosPersonaSerializer,
        responses=RESPUESTAS,
    )
    def post(self, request):
        datos = DatosPersonaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        membresia, creada = altas.alta_administrador(
            request.user, ip_origen=ip_cliente(request), **datos.validated_data
        )
        return _responder(membresia, creada)


class AltaCuidadorFijoView(APIView):
    @extend_schema(
        operation_id="alta_cuidador_fijo",
        tags=["Altas"],
        summary="Crear la cuenta de un cuidador fijo aprobado",
        description=DESCRIPCION + (
            "La llama `ms-cuidadores` al aprobar al fijo, con el JWT del administrador que aprueba. "
            "Sin foto ni jornada. Devuelve `perfil_id`, que `ms-cuidadores` guarda en el cuidador."
        ),
        request=DatosPersonaSerializer,
        responses=RESPUESTAS,
    )
    def post(self, request):
        datos = DatosPersonaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        membresia, creada = altas.alta_cuidador_fijo(
            request.user, ip_origen=ip_cliente(request), **datos.validated_data
        )
        return _responder(membresia, creada)


def _responder(membresia, creada: bool) -> Response:
    clave = getattr(membresia, "clave_temporal", ENVIADA)
    membresia = services.con_perfiles([membresia])[0]
    membresia.clave_temporal = clave
    codigo = status.HTTP_201_CREATED if creada else status.HTTP_200_OK
    return Response(AltaConCuentaSerializer(membresia).data, status=codigo)
