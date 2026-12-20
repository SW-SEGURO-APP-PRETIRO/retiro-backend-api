from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from estudiantes.models import Estudiante, RelacionPadreEstudiante


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class EstudianteSerializer(serializers.ModelSerializer):
    curso_id = serializers.IntegerField(min_value=1)

    class Meta:
        model = Estudiante
        fields = [
            "id",
            "institucion_id",
            "cedula",
            "nombres",
            "apellidos",
            "fecha_nacimiento",
            "curso_id",
            "hora_salida_especial",
            "foto_key",
            "estado",
        ]
        read_only_fields = ["id", "institucion_id", "foto_key"]

    def validate_nombres(self, value: str) -> str:
        limpio = (value or "").strip()
        if not limpio:
            raise serializers.ValidationError("Los nombres del estudiante son obligatorios.")
        return limpio

    def validate_apellidos(self, value: str) -> str:
        limpio = (value or "").strip()
        if not limpio:
            raise serializers.ValidationError("Los apellidos del estudiante son obligatorios.")
        return limpio


@extend_schema_field(OpenApiTypes.BINARY)
class BinaryFileField(serializers.FileField):
    """Campo de archivo binario para que OpenAPI emita type: string, format: binary."""


class FotoDocumentoUploadSerializer(serializers.Serializer):
    foto = BinaryFileField()


class RelacionPadreEstudianteSerializer(serializers.ModelSerializer):
    estudiante_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = RelacionPadreEstudiante
        fields = ["id", "institucion_id", "padre_perfil_id", "estudiante_id", "vigente"]
        read_only_fields = fields


class CrearRelacionPadreEstudianteSerializer(serializers.Serializer):
    padre_perfil_id = serializers.IntegerField(min_value=1)
    estudiante_id = serializers.IntegerField(min_value=1)
