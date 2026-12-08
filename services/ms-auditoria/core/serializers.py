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
