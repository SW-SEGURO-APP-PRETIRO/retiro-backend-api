from django.conf import settings
from django.db import connection
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import EventoAuditoria
from core.serializers import EventoAuditoriaSerializer
from core.verificacion import verificar_cadena_y_alertar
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

    Filtrado por institución salvo para ADMIN_SISTEMA, que ve todo.
    """

    serializer_class = EventoAuditoriaSerializer
    pagination_class = AuditoriaPaginacion
    permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA", "ADMIN_ESCOLAR")]

    def get_queryset(self):
        qs = EventoAuditoria.objects.order_by("-fecha")
        usuario = self.request.user
        if usuario.rol == "ADMIN_ESCOLAR":
            qs = qs.filter(institucion_id=usuario.institucion_id)
        return qs


class VerificarCadenaView(APIView):
    """GET /api/v1/auditoria/verificar/?institucion_id=4 — recalcula la cadena de hash
    de esa institución (BE-4.1). Si está rota, además de reportarlo aquí, publica una
    alerta de actividad sospechosa (ver core/verificacion.py)."""

    permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA")]

    def get(self, request):
        crudo = request.query_params.get("institucion_id")
        if crudo is None:
            return Response({"detalle": "institucion_id es requerido."}, status=400)
        try:
            institucion_id = int(crudo)
        except ValueError:
            return Response({"detalle": "institucion_id debe ser un entero."}, status=400)

        valida, motivo = verificar_cadena_y_alertar(institucion_id)
        return Response({"institucion_id": institucion_id, "valida": valida, "motivo": motivo})
