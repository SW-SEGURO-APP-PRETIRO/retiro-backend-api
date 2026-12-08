from django.conf import settings
from django.db import connection
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.models import EventoAuditoria
from core.serializers import EventoAuditoriaSerializer
from shared.jwt_auth import RolePermission


@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class AuditoriaListView(ListAPIView):
    """GET /api/v1/auditoria/ — solo lectura (HU-35, RS-21).

    Filtrado por institución salvo para ADMIN_SISTEMA, que ve todo.
    """

    serializer_class = EventoAuditoriaSerializer
    permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA", "ADMIN_ESCOLAR")]

    def get_queryset(self):
        qs = EventoAuditoria.objects.order_by("-fecha")
        usuario = self.request.user
        if usuario.rol == "ADMIN_ESCOLAR":
            qs = qs.filter(institucion_id=usuario.institucion_id)
        return qs
