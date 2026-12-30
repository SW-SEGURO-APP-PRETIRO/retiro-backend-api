from django.conf import settings
from rest_framework import serializers

from retiros.emision import Modalidad

MAX_ID = 2**63 - 1


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class AbrirSesionSerializer(serializers.Serializer):
    autorizacion_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=MAX_ID),
        min_length=1,
        max_length=settings.MAX_HERMANOS_POR_PASE,
        help_text="Las autorizaciones propias, una por estudiante y sin repetir. Varias forman un pase grupal: solo "
        "hermanos del mismo padre con la misma hora de salida.",
    )
    modalidad = serializers.ChoiceField(
        choices=Modalidad.choices,
        help_text=(
            "NORMAL: desde la hora de apertura del plantel hasta la hora de salida más la holgura. "
            "ANTICIPADA: solo antes de la hora de salida, por los minutos que configuró el plantel."
        ),
    )

    def validate_autorizacion_ids(self, ids):
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("No repita autorizaciones.")
        return ids


class EmitirEstaticoSerializer(serializers.Serializer):
    autorizacion_id = serializers.IntegerField(min_value=1, max_value=MAX_ID)


class CodigoDinamicoSerializer(serializers.Serializer):
    sesion_id = serializers.IntegerField(source="sesion.pk")
    sesion_expira_en = serializers.DateTimeField(source="sesion.expira_en")
    token = serializers.CharField(help_text="Contenido del QR. No se puede volver a pedir: se rota.")
    numero_rotacion = serializers.IntegerField(source="pase.numero_rotacion")
    expira_en = serializers.DateTimeField(
        source="pase.expira_en", help_text="Fin de este código, 30 segundos después de crearlo. Rote antes."
    )


class ValidarSerializer(serializers.Serializer):
    token = serializers.RegexField(
        r"\A[A-Za-z0-9_-]{43}\Z",
        help_text="Contenido del QR, 43 caracteres. No se guarda en claro.",
    )
    puerta_id = serializers.IntegerField(min_value=1, max_value=MAX_ID)


class FotoDocumentoSerializer(serializers.Serializer):
    contenido = serializers.CharField(help_text="Imagen en base64, solo para esta respuesta.")
    tipo = serializers.CharField(help_text="Tipo MIME. Empieza por `image/`.")


class PersonaPuertaSerializer(serializers.Serializer):
    nombres = serializers.CharField()
    apellidos = serializers.CharField()
    numero_documento = serializers.CharField()
    foto_documento = FotoDocumentoSerializer(
        allow_null=True,
        help_text="Null en el pase del propio padre. El fijo y el temporal sí la traen.",
    )


class EstudiantePuertaSerializer(serializers.Serializer):
    estudiante_id = serializers.IntegerField()
    nombres = serializers.CharField()
    apellidos = serializers.CharField()
    numero_documento = serializers.CharField()
    foto_documento = FotoDocumentoSerializer()
    pendiente = serializers.BooleanField(
        help_text="True si ese estudiante aún no tiene un retiro registrado en el día local."
    )


class ValidacionSerializer(serializers.Serializer):
    pase_id = serializers.IntegerField()
    tipo = serializers.CharField()
    modalidad = serializers.CharField(
        allow_null=True, help_text="NORMAL o ANTICIPADA. Null en el QR estático del temporal."
    )
    quien_retira = PersonaPuertaSerializer()
    estudiantes = EstudiantePuertaSerializer(many=True)


class CodigoEstaticoSerializer(serializers.Serializer):
    pase_id = serializers.IntegerField(source="pase.pk")
    token = serializers.CharField(help_text="Contenido del QR. Es el mismo durante todo el rango.")
    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    vence_hoy_en = serializers.DateTimeField(
        allow_null=True, help_text="Hora de salida de hoy más la holgura. Null si hoy no está en el rango."
    )
    expira_en = serializers.DateTimeField(source="pase.expira_en", help_text="Fin del último día del rango.")
