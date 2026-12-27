from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.models import MensajeChat, Notificacion, SalaChat


class _UltimoMensajeSerializer(serializers.Serializer):
    contenido = serializers.CharField()
    enviado_en = serializers.DateTimeField()
    autor_id = serializers.IntegerField()


class NotificacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notificacion
        fields = [
            "id", "tipo", "titulo", "mensaje", "referencia",
            "leida", "creada_en", "leida_en",
        ]
        read_only_fields = fields


class SalaChatSerializer(serializers.ModelSerializer):
    ultimo_mensaje = serializers.SerializerMethodField()

    class Meta:
        model = SalaChat
        fields = ["id", "institucion_id", "tipo", "nombre", "creada_en", "ultimo_mensaje"]
        read_only_fields = fields

    @extend_schema_field(_UltimoMensajeSerializer(allow_null=True))
    def get_ultimo_mensaje(self, obj):
        if hasattr(obj, "_ultimo_mensaje_cache"):
            msg = obj._ultimo_mensaje_cache
        else:
            msg = MensajeChat.objects.filter(sala_id=obj.pk).order_by("-enviado_en", "-id").first()
        if not msg:
            return None
        return {"contenido": msg.contenido, "enviado_en": msg.enviado_en, "autor_id": msg.autor_id}


class CrearSalaPrivadaSerializer(serializers.Serializer):
    destinatario_id = serializers.IntegerField(min_value=1)
    nombre = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    institucion_id = serializers.IntegerField(required=False, allow_null=True, default=None)


class MensajeChatSerializer(serializers.ModelSerializer):
    leido_por = serializers.SerializerMethodField()

    class Meta:
        model = MensajeChat
        fields = ["id", "sala", "institucion_id", "autor_id", "contenido", "enviado_en", "leido_por"]
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.IntegerField()))
    def get_leido_por(self, obj):
        from core.services import leido_por

        return leido_por(obj)


class EnviarMensajeChatSerializer(serializers.Serializer):
    contenido = serializers.CharField(max_length=2000, trim_whitespace=True)
    institucion_id = serializers.IntegerField(required=False, allow_null=True, default=None)


class DispositivoFCMSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=255, trim_whitespace=True)


class SaludSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class ErrorDetalleSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class ActualizadasSerializer(serializers.Serializer):
    actualizadas = serializers.IntegerField()


class SalaConMensajesSerializer(serializers.Serializer):
    sala = SalaChatSerializer()
    mensajes = MensajeChatSerializer(many=True)


class ContactosSerializer(serializers.Serializer):
    contactos = serializers.ListField(child=serializers.IntegerField())


class UsuariosConectadosSerializer(serializers.Serializer):
    disponible = serializers.BooleanField()
    usuarios = serializers.ListField(child=serializers.IntegerField())
