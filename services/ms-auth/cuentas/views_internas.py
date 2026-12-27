"""Rutas para otros microservicios. No pasan por el gateway y exigen `X-Internal-Service-Token`.

La respuesta es plana, sin `datos`: es la forma que ya lee `ms-instituciones`.
"""
import hmac

from django.conf import settings
from django.http import Http404
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from cuentas import altas
from cuentas import serializers as s
from cuentas.errores import ErrorAuth


class EsServicioInterno(BasePermission):
    def has_permission(self, request, view) -> bool:
        recibido = request.headers.get("X-Internal-Service-Token", "")
        esperado = settings.INTERNAL_SERVICE_TOKEN
        # Dos cadenas vacías son iguales: sin token configurado no entra nadie.
        return bool(esperado) and hmac.compare_digest(recibido.encode(), esperado.encode())


class _Interna(APIView):
    authentication_classes = []
    permission_classes = [EsServicioInterno]

    def leer(self, request, serializer) -> dict:
        datos = serializer(data=request.data)
        datos.is_valid(raise_exception=True)
        return datos.validated_data


class PostulantesView(_Interna):
    def post(self, request):
        datos = self.leer(request, s.PostulanteSerializer)
        usuario_id = altas.registrar_postulante(
            institucion_id=datos["institucion_id"],
            correo=datos["correo"],
            password_hash=datos["password_hash"],
            persona={campo: datos[campo] for campo in ("cedula", "nombres", "apellidos", "telefono")},
        )
        return Response({"usuario_id": usuario_id}, status=201)


class AccionPostulanteView(_Interna):
    acciones = {
        "activar": altas.activar_postulante,
        "desactivar": altas.desactivar_postulante,
        "compensar": altas.compensar_postulante,
    }

    def post(self, request, institucion_id, accion):
        if accion not in self.acciones:
            raise Http404
        datos = self.leer(request, s.AccionPostulanteSerializer)
        if datos["institucion_id"] != institucion_id:
            raise ErrorAuth
        self.acciones[accion](institucion_id, datos["usuario_id"])
        return Response({})


class CuentasView(_Interna):
    def post(self, request):
        return Response({"usuario_id": altas.crear_cuenta(**self.leer(request, s.CuentaSerializer))}, status=201)


class ActivarCuentaView(_Interna):
    def post(self, request, usuario_id):
        self.leer(request, s.VacioSerializer)
        altas.activar_cuenta(usuario_id)
        return Response({})
