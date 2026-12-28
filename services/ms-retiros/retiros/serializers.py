from rest_framework import serializers

from retiros.emision import Modalidad

MAX_ID = 2**63 - 1


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class AbrirSesionSerializer(serializers.Serializer):
    # Lista de un elemento: BE-3.3 admitirá hermanos sin cambiar la forma de la petición.
    autorizacion_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=MAX_ID),
        min_length=1,
        max_length=1,
        help_text="La autorización propia. Por ahora solo una; los pases grupales llegan con BE-3.3.",
    )
    modalidad = serializers.ChoiceField(
        choices=Modalidad.choices,
        help_text="NORMAL: de 06:00 a la hora de salida. ANTICIPADA: antes de la hora de salida, dura 20 minutos.",
    )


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


class CodigoEstaticoSerializer(serializers.Serializer):
    pase_id = serializers.IntegerField(source="pase.pk")
    token = serializers.CharField(help_text="Contenido del QR. Es el mismo durante todo el rango.")
    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField()
    vence_hoy_en = serializers.DateTimeField(
        allow_null=True, help_text="Hora de salida de hoy más la holgura. Null si hoy no está en el rango."
    )
    expira_en = serializers.DateTimeField(source="pase.expira_en", help_text="Fin del último día del rango.")
