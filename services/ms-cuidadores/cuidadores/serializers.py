from rest_framework import serializers

from cuidadores.autorizaciones import esta_vigente
from cuidadores.models import AutorizacionCuidador, Cuidador


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class FiltrosSerializer(serializers.Serializer):
    estado = serializers.ChoiceField(choices=AutorizacionCuidador.Estado.choices, required=False)
    tipo = serializers.ChoiceField(choices=Cuidador.Tipo.choices, required=False, source="cuidador__tipo")
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)


class _DatosCuidadorSerializer(serializers.Serializer):
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    cedula = serializers.CharField(max_length=10)
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    foto_documento = serializers.FileField(help_text="Foto del documento: solo PNG, hasta 5 MB.")


class SolicitudFijoSerializer(_DatosCuidadorSerializer):
    correo = serializers.EmailField(
        max_length=254, help_text="Se guarda cifrado hasta crear la cuenta del fijo, que recibe ahí su clave."
    )


class TemporalSerializer(_DatosCuidadorSerializer):
    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField(help_text="De 1 a 7 días, contando el primero.")


class TitularSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    perfil_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    cedula = serializers.CharField(max_length=10)
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)


class RechazoSerializer(serializers.Serializer):
    motivo_rechazo = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class CuidadorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Cuidador
        fields = ["id", "tipo", "es_titular", "nombres", "apellidos"]
        read_only_fields = fields


class CuidadorDetalleSerializer(CuidadorSerializer):
    class Meta(CuidadorSerializer.Meta):
        fields = [*CuidadorSerializer.Meta.fields, "cedula"]
        read_only_fields = fields


class AutorizacionSerializer(serializers.ModelSerializer):
    cuidador = CuidadorSerializer(read_only=True)
    vigente = serializers.SerializerMethodField(
        help_text="Aprobada, sin vencer y con la firma correcta. Un temporal vencido sigue en APROBADA."
    )

    class Meta:
        model = AutorizacionCuidador
        fields = [
            "id", "estudiante_id", "cuidador", "estado", "vigente", "fecha_inicio", "fecha_fin",
            "solicitada_por_perfil_id", "solicitada_en", "acceso_emitido_en", "rechazada_en", "motivo_rechazo",
            "revocada_en",
        ]
        read_only_fields = fields

    def get_vigente(self, autorizacion) -> bool:
        return esta_vigente(autorizacion)


class AutorizacionDetalleSerializer(AutorizacionSerializer):
    # La cédula solo va en el detalle, no en el listado.
    cuidador = CuidadorDetalleSerializer(read_only=True)
