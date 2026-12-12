from django.conf import settings
from django.db import connection
from django.db.models import Q
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.models import GLOBAL, EventoAuditoria
from core.serializers import EventoAuditoriaSerializer
from shared.jwt_auth import RolePermission


@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class AuditoriaPaginacion(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class AuditoriaListView(ListAPIView):
    """GET /api/v1/auditoria/ — solo lectura, paginada (HU-35, RS-21).

    ADMIN_ESCOLAR ve eventos operativos de su institución; ADMIN_SISTEMA ve eventos
    técnicos o globales.
    """

    serializer_class = EventoAuditoriaSerializer
    pagination_class = AuditoriaPaginacion
    permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA", "ADMIN_ESCOLAR")]

    def get_queryset(self):
        qs = EventoAuditoria.objects.order_by("-fecha")
        usuario = self.request.user
        if usuario.rol == "ADMIN_ESCOLAR":
            qs = qs.filter(
                institucion_id=usuario.institucion_id,
                categoria=EventoAuditoria.Categoria.OPERATIVA,
            )
        else:
            qs = qs.filter(Q(categoria=EventoAuditoria.Categoria.TECNICA) | Q(institucion_id=GLOBAL))
        return qs
