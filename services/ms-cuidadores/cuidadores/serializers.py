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
