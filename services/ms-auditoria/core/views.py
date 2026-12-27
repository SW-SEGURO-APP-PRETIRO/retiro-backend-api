from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.utils.dateparse import parse_date
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import GLOBAL, EventoAuditoria
from core.serializers import (
    ErrorDetalleSerializer,
    EventoAuditoriaSerializer,
    SaludSerializer,
    VerificarCadenaSerializer,
)
from core.verificacion import verificar_cadena_y_alertar
from shared.jwt_auth import RolePermission


class FiltroInvalido(Exception):
    def __init__(self, detalle: str):
        self.detalle = detalle


def _parse_fecha_o_invalido(valor_crudo: str, nombre_parametro: str):
    # #39: parse_date no captura el ValueError de una fecha con formato correcto
    # pero imposible (p. ej. "2026-02-30"); sin este try/except, la vista
    # respondía 500 en vez de 400 como con cualquier otro filtro invalido.
    try:
        valor = parse_date(valor_crudo)
    except ValueError:
        valor = None
    if valor is None:
        raise FiltroInvalido(f"{nombre_parametro} debe tener formato YYYY-MM-DD.")
    return valor


@extend_schema(responses=SaludSerializer)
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
    """GET /api/v1/auditoria/ — solo lectura, paginada (HU-35, RS-21, BE-4.2).

    Aislamiento por rol: ADMIN_SISTEMA ve solo eventos TECNICA o globales
    (institucion_id = 0); ADMIN_ESCOLAR ve solo eventos OPERATIVA de su propia
    institución. Ninguno de los dos ve la categoría/institución del otro.

    Filtros opcionales por query string: fecha_desde, fecha_hasta (YYYY-MM-DD),
    tipo (coincidencia exacta) y resultado (EXITO|FALLO).
    """

    serializer_class = EventoAuditoriaSerializer
    pagination_class = AuditoriaPaginacion
    permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA", "ADMIN_ESCOLAR")]

    def get_queryset(self):
        qs = EventoAuditoria.objects.order_by("-fecha")
        usuario = self.request.user
        if usuario.rol == "ADMIN_ESCOLAR":
            qs = qs.filter(institucion_id=usuario.institucion_id, categoria=EventoAuditoria.Categoria.OPERATIVA)
        else:
            qs = qs.filter(Q(categoria=EventoAuditoria.Categoria.TECNICA) | Q(institucion_id=GLOBAL))

        try:
            qs = self._aplicar_filtros(qs)
        except FiltroInvalido as exc:
            # DRF no tiene un canal limpio para devolver 400 desde get_queryset; se
            # guarda el detalle y list() lo convierte en Response antes de paginar.
            self._error_filtro = exc.detalle
            return qs.none()
        return qs

    def _aplicar_filtros(self, qs):
        parametros = self.request.query_params

        fecha_desde = parametros.get("fecha_desde")
        if fecha_desde:
            valor = _parse_fecha_o_invalido(fecha_desde, "fecha_desde")
            qs = qs.filter(fecha__date__gte=valor)

        fecha_hasta = parametros.get("fecha_hasta")
        if fecha_hasta:
            valor = _parse_fecha_o_invalido(fecha_hasta, "fecha_hasta")
            qs = qs.filter(fecha__date__lte=valor)

        tipo = parametros.get("tipo")
        if tipo:
            qs = qs.filter(tipo=tipo)

        resultado = parametros.get("resultado")
        if resultado:
            if resultado not in EventoAuditoria.Resultado.values:
                raise FiltroInvalido(f"resultado debe ser uno de {EventoAuditoria.Resultado.values}.")
            qs = qs.filter(resultado=resultado)

        return qs

    def list(self, request, *args, **kwargs):
        self._error_filtro = None
        response = super().list(request, *args, **kwargs)
        if self._error_filtro:
            return Response({"detalle": self._error_filtro}, status=400)
        return response


class VerificarCadenaView(APIView):
    """GET /api/v1/auditoria/verificar/?institucion_id=4 — recalcula la cadena de hash
    de esa institución (BE-4.1). Si está rota, además de reportarlo aquí, publica una
    alerta de actividad sospechosa (ver core/verificacion.py)."""

    permission_classes = [IsAuthenticated, RolePermission("ADMIN_SISTEMA")]

    @extend_schema(responses={200: VerificarCadenaSerializer, 400: ErrorDetalleSerializer})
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
