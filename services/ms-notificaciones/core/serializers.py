from rest_framework import serializers

from core.models import Notificacion


class NotificacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notificacion
        fields = [
            "id", "tipo", "titulo", "mensaje", "referencia",
            "leida", "creada_en", "leida_en",
        ]
        read_only_fields = fields


class DispositivoFCMSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=255, trim_whitespace=True)


class SaludSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class ErrorDetalleSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class ActualizadasSerializer(serializers.Serializer):
    actualizadas = serializers.IntegerField()
