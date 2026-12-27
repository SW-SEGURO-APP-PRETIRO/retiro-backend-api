from rest_framework import serializers

from core.models import EventoAuditoria


class EventoAuditoriaSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventoAuditoria
        fields = [
            "id",
            "institucion_id",
            "secuencia",
            "categoria",
            "tipo",
            "actor_id",
            "ip_origen",
            "resultado",
            "detalle",
            "fecha",
            "hash_anterior",
            "hash_propio",
        ]
        read_only_fields = fields


class SaludSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class VerificarCadenaSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField()
    valida = serializers.BooleanField()
    motivo = serializers.CharField(allow_null=True)


class ErrorDetalleSerializer(serializers.Serializer):
    detalle = serializers.CharField()
