"""Ficha del estudiante para la puerta. La lee ms-retiros con el token interno, no el JWT del guardia."""
import base64
import logging

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from estudiantes.authentication import TokenServicioInterno
from estudiantes.models import Estudiante
from estudiantes.storage import ObjectStorageError, get_object_storage
from shared.fotos_documento import FotoDocumentoInvalidaError, descifrar_foto_documento

logger = logging.getLogger(__name__)

_TOPE_FOTO = 8_000_000


class ConsultaFichaSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField(min_value=1)


class FotoDocumentoSerializer(serializers.Serializer):
    contenido = serializers.CharField()
    tipo = serializers.CharField()


class FichaInternaSerializer(serializers.Serializer):
    """Sin fecha de nacimiento ni clave del objeto cifrado."""

    id = serializers.IntegerField()
    institucion_id = serializers.IntegerField()
    nombres = serializers.CharField()
    apellidos = serializers.CharField()
    numero_documento = serializers.CharField()
    estado = serializers.ChoiceField(choices=Estudiante.Estado.choices)
    curso_id = serializers.IntegerField()
    hora_salida_especial = serializers.TimeField(allow_null=True)
    foto_documento = FotoDocumentoSerializer(allow_null=True)


class FichaNoDisponible(Exception):
    """La foto no se pudo leer. El texto no cita la clave del objeto."""


def ficha_puerta(institucion_id: int, estudiante_id: int) -> dict | None:
    estudiante = Estudiante.objects.filter(pk=estudiante_id, institucion_id=institucion_id).first()
    if estudiante is None:
        return None
    return {
        "id": estudiante.pk,
        "institucion_id": estudiante.institucion_id,
        "nombres": estudiante.nombres,
        "apellidos": estudiante.apellidos,
        "numero_documento": estudiante.cedula,
        "estado": estudiante.estado,
        "curso_id": estudiante.curso_id,
        "hora_salida_especial": estudiante.hora_salida_especial,
        "foto_documento": _foto(estudiante),
    }


def _foto(estudiante: Estudiante) -> dict | None:
    if not estudiante.foto_key:
        return None
    try:
        claro, mime = descifrar_foto_documento(get_object_storage().obtener(estudiante.foto_key))
    except (ObjectStorageError, FotoDocumentoInvalidaError) as exc:
        logger.error("No se pudo leer la foto del estudiante %s: %s", estudiante.pk, type(exc).__name__)
        raise FichaNoDisponible("No se pudo leer la foto del documento.") from exc
    texto = base64.b64encode(claro).decode("ascii")
    if not isinstance(mime, str) or not mime.startswith("image/") or len(texto) > _TOPE_FOTO:
        raise FichaNoDisponible("No se pudo leer la foto del documento.")
    return {"contenido": texto, "tipo": mime}


class FichaInternaView(APIView):
    authentication_classes = [TokenServicioInterno]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="ficha_estudiante_puerta",
        tags=["Internos"],
        summary="Nombres, cédula, estado y foto del estudiante, para la puerta",
        description=(
            "Para ms-retiros, con `X-Internal-Service-Token`. No incluye la fecha de nacimiento ni la clave "
            "de la foto. Si la foto no se puede leer, responde 503 y no devuelve el resto."
        ),
        parameters=[ConsultaFichaSerializer],
        responses={
            200: FichaInternaSerializer,
            401: OpenApiResponse(description="Falta el token de servicio o no es válido."),
            404: OpenApiResponse(description="No existe en ese plantel."),
            503: OpenApiResponse(description="No se pudo leer la foto del documento."),
        },
    )
    def get(self, request, pk: int):
        consulta = ConsultaFichaSerializer(data=request.query_params)
        consulta.is_valid(raise_exception=True)
        try:
            cuerpo = ficha_puerta(consulta.validated_data["institucion_id"], pk)
        except FichaNoDisponible as exc:
            return Response({"detalle": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        if cuerpo is None:
            return Response({"detalle": "El estudiante no existe."}, status=status.HTTP_404_NOT_FOUND)
        return Response(FichaInternaSerializer(cuerpo).data)
