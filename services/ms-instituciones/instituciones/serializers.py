import re

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from instituciones.models import Curso, Institucion, Puerta
from instituciones.validadores import (
    validar_cedula_ec,
    validar_contrasena_postulacion,
    validar_hora_apertura_qr,
    validar_ruc_ec,
    validar_zona_horaria,
)


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class NombreInstitucionInternoSerializer(serializers.Serializer):
    nombre = serializers.CharField(read_only=True)


class RetencionInstitucionInternoSerializer(serializers.Serializer):
    """Solo lo que el job de purga necesita. Sin nombre, RUC ni contacto."""

    retencion_foto_entrega_dias = serializers.IntegerField(min_value=30, max_value=365)
    zona_horaria = serializers.CharField()


class AdminEscolarPostulanteSerializer(serializers.Serializer):
    correo = serializers.EmailField(max_length=254)
    cedula = serializers.CharField(max_length=10, validators=[validar_cedula_ec])
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    telefono = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    contrasena = serializers.CharField(
        write_only=True,
        min_length=10,
        max_length=64,
        trim_whitespace=False,
    )

    def validate_telefono(self, value: str) -> str:
        limpio = re.sub(r"[\s().-]", "", value or "")
        if len(limpio) > 15:
            raise serializers.ValidationError("El teléfono del administrador tiene demasiados dígitos.")
        return value.strip()


class RegistroInstitucionSerializer(serializers.ModelSerializer):
    # Sin UniqueValidator de DRF: evita distinguir en 400 si el RUC o correo ya existen
    # frente a un 409 de ms-auth (ambos devuelven el mismo 409 genérico desde el servicio).
    ruc = serializers.CharField(max_length=13, validators=[validar_ruc_ec])
    correo = serializers.EmailField(max_length=254)
    admin_escolar = AdminEscolarPostulanteSerializer(write_only=True)

    class Meta:
        model = Institucion
        fields = [
            "nombre",
            "ruc",
            "direccion",
            "telefono",
            "correo",
            "responsable",
            "admin_escolar",
        ]

    def validate(self, attrs):
        admin = attrs["admin_escolar"]
        try:
            validar_contrasena_postulacion(
                admin["contrasena"],
                correo=admin["correo"],
                nombre_institucion=attrs["nombre"],
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"admin_escolar": {"contrasena": exc.messages}}) from exc
        return attrs


class InstitucionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Institucion
        fields = [
            "id",
            "nombre",
            "ruc",
            "direccion",
            "telefono",
            "correo",
            "responsable",
            "estado",
            "motivo_estado",
            "zona_horaria",
            "retencion_foto_entrega_dias",
            "holgura_minutos",
            "hora_apertura_qr",
            "duracion_anticipada_minutos",
            "margen_previo_minutos",
            "creada_en",
            "creada_por_id",
            "resuelta_en",
            "resuelta_por_id",
        ]
        read_only_fields = fields


class MiInstitucionUpdateSerializer(serializers.ModelSerializer):
    ruc = serializers.CharField(max_length=13, validators=[validar_ruc_ec], required=False)
    zona_horaria = serializers.CharField(max_length=64, validators=[validar_zona_horaria], required=False)
    retencion_foto_entrega_dias = serializers.IntegerField(min_value=30, max_value=365, required=False)
    holgura_minutos = serializers.IntegerField(min_value=15, max_value=45, required=False)
    hora_apertura_qr = serializers.TimeField(validators=[validar_hora_apertura_qr], required=False)
    duracion_anticipada_minutos = serializers.IntegerField(min_value=5, max_value=30, required=False)
    margen_previo_minutos = serializers.IntegerField(min_value=0, max_value=30, required=False)

    class Meta:
        model = Institucion
        fields = [
            "nombre",
            "ruc",
            "direccion",
            "telefono",
            "responsable",
            "zona_horaria",
            "retencion_foto_entrega_dias",
            "holgura_minutos",
            "hora_apertura_qr",
            "duracion_anticipada_minutos",
            "margen_previo_minutos",
        ]


class AccionSinCuerpoSerializer(serializers.Serializer):
    pass


class MotivoObligatorioSerializer(serializers.Serializer):
    motivo = serializers.CharField(max_length=255)

    def validate_motivo(self, value: str) -> str:
        limpio = (value or "").strip()
        if not limpio:
            raise serializers.ValidationError("El motivo es obligatorio.")
        return limpio


class CursoSerializer(serializers.ModelSerializer):
    institucion_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Curso
        fields = ["id", "institucion_id", "nombre", "hora_salida", "activo"]
        read_only_fields = ["id", "institucion_id"]

    def validate_nombre(self, value: str) -> str:
        limpio = (value or "").strip()
        if not limpio:
            raise serializers.ValidationError("El nombre del curso es obligatorio.")
        return limpio


class PuertaSerializer(serializers.ModelSerializer):
    institucion_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Puerta
        fields = ["id", "institucion_id", "nombre", "activa"]
        read_only_fields = ["id", "institucion_id"]

    def validate_nombre(self, value: str) -> str:
        limpio = (value or "").strip()
        if not limpio:
            raise serializers.ValidationError("El nombre de la puerta es obligatorio.")
        return limpio
