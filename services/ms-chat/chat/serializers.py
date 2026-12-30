from rest_framework import serializers

from chat.models import MensajeChat, SalaChat
from chat.salas import MAX_CONTENIDO, leido_por, participantes

MAX_ID = 9223372036854775807


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class SaludSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class UltimoMensajeSerializer(serializers.ModelSerializer):
    class Meta:
        model = MensajeChat
        fields = ["id", "autor_id", "contenido", "enviado_en"]


class SalaSerializer(serializers.ModelSerializer):
    participantes = serializers.SerializerMethodField(help_text="Solo en las privadas. En la general va vacío.")

    class Meta:
        model = SalaChat
        fields = ["id", "tipo", "nombre", "creada_en", "participantes"]

    def get_participantes(self, sala) -> list[int]:
        return participantes(sala) if sala.tipo == SalaChat.Tipo.PRIVADA else []


class SalaResumenSerializer(SalaSerializer):
    ultimo_mensaje = UltimoMensajeSerializer(allow_null=True, read_only=True)

    class Meta(SalaSerializer.Meta):
        fields = [*SalaSerializer.Meta.fields, "ultimo_mensaje"]


class AbrirPrivadaSerializer(serializers.Serializer):
    destinatario_id = serializers.IntegerField(min_value=1, max_value=MAX_ID)
    nombre = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class MensajeSerializer(serializers.ModelSerializer):
    sala = serializers.IntegerField(source="sala_id", read_only=True)
    leido_por = serializers.SerializerMethodField()

    class Meta:
        model = MensajeChat
        fields = ["id", "sala", "autor_id", "contenido", "enviado_en", "leido_por"]

    def get_leido_por(self, mensaje) -> list[int]:
        return leido_por(mensaje)


class EnviarMensajeSerializer(serializers.Serializer):
    contenido = serializers.CharField(max_length=MAX_CONTENIDO)


class PaginaConsultaSerializer(serializers.Serializer):
    antes_de = serializers.IntegerField(
        min_value=1, max_value=MAX_ID, required=False, help_text="Id del mensaje más antiguo que ya se tiene."
    )


class PaginaMensajesSerializer(serializers.Serializer):
    sala = SalaSerializer()
    mensajes = MensajeSerializer(many=True)
    hay_mas = serializers.BooleanField(help_text="Quedan mensajes anteriores.")


class ContactosSerializer(serializers.Serializer):
    contactos = serializers.ListField(child=serializers.IntegerField())


class ConectadosSerializer(serializers.Serializer):
    disponible = serializers.BooleanField(help_text="False si no se pudo consultar la presencia.")
    usuarios = serializers.ListField(child=serializers.IntegerField())
