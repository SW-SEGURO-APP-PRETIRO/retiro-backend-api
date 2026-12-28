from django.conf import settings
from django.db import connection
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response
from rest_framework.views import APIView

from cuentas import administracion, services, sustitucion
from cuentas import serializers as s
from cuentas.autenticacion import AccessVigente, EsAdminSistema
from cuentas.errores import AutenticacionFallida, ReautenticacionFallida, SesionInvalida


@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return Response({"estado": "ok", "servicio": settings.SERVICE_NAME})


class _Publica(APIView):
    """La credencial va en el cuerpo. Si además hace falta un Bearer, la vista agrega `AccessVigente`.

    El contrato es contracts/auth.openapi.json.
    """

    authentication_classes = []
    permission_classes = []

    def post(self, request):
        datos = self.serializer(data=request.data)
        datos.is_valid(raise_exception=True)
        respuesta = Response({"datos": self.ejecutar(**datos.validated_data) or {}, "mensaje": self.mensaje})
        # Lleva tokens o el secreto TOTP: ningún intermediario debe guardarla.
        respuesta["Cache-Control"] = "no-store"
        return respuesta


class IngresarView(_Publica):
    serializer = s.IngresoSerializer
    mensaje = "Credenciales comprobadas."
    # Un cuerpo inválido responde igual que un ingreso fallido: el contrato no define 400 aquí.
    error_de_esquema = AutenticacionFallida

    def ejecutar(self, **datos):
        return services.ingresar(**datos)


class RefrescarView(_Publica):
    serializer = s.RefreshSerializer
    mensaje = "Sesión renovada."
    error_de_esquema = SesionInvalida

    def ejecutar(self, **datos):
        return services.refrescar(**datos)


class CerrarSesionView(_Publica):
    authentication_classes = [AccessVigente]
    serializer = s.RefreshSerializer
    mensaje = "Sesión cerrada."
    error_de_esquema = SesionInvalida

    def ejecutar(self, **datos):
        return services.cerrar_sesion(self.request.user, **datos)


class ReautenticarView(_Publica):
    authentication_classes = [AccessVigente]
    serializer = s.ReautenticacionSerializer
    mensaje = "Identidad comprobada."
    error_de_esquema = ReautenticacionFallida

    def ejecutar(self, **datos):
        return services.reautenticar(self.request.user, **datos)


class CambiarTemporalView(_Publica):
    serializer = s.CambioTemporalSerializer
    mensaje = "Clave cambiada. Confirme el código de su aplicación."

    def ejecutar(self, **datos):
        return services.cambiar_contrasena_temporal(**datos)


class EnrolarView(_Publica):
    serializer = s.TicketSerializer
    mensaje = "Confirme el código de su aplicación."

    def ejecutar(self, **datos):
        return services.enrolar_totp(**datos)


class ConfirmarEnrolamientoView(_Publica):
    serializer = s.ConfirmacionEnrolamientoSerializer
    mensaje = "Segundo factor activo. Ya puede ingresar."

    def ejecutar(self, **datos):
        return services.confirmar_enrolamiento(**datos)


class SolicitarRecuperacionView(_Publica):
    serializer = s.SolicitudRecuperacionSerializer
    mensaje = "Si el correo existe, recibirá un enlace. Revise también el correo no deseado."

    def ejecutar(self, **datos):
        return services.solicitar_recuperacion(**datos)


class ConfirmarRecuperacionView(_Publica):
    serializer = s.ConfirmacionRecuperacionSerializer
    mensaje = (
        "Clave reemplazada. Ingrese con su código de verificación. "
        "Si falló varias veces seguidas, espere 15 minutos."
    )

    def ejecutar(self, **datos):
        return services.confirmar_recuperacion(**datos)


class _DeAdminSistema(APIView):
    authentication_classes = [AccessVigente]
    permission_classes = [EsAdminSistema]

    def leer(self, serializer, datos) -> dict:
        leido = serializer(data=datos)
        leido.is_valid(raise_exception=True)
        return leido.validated_data

    def responder(self, datos: dict, mensaje: str) -> Response:
        # Lleva correos: ningún intermediario debe guardarla.
        return Response({"datos": datos, "mensaje": mensaje}, headers={"Cache-Control": "no-store"})


class CuentasView(_DeAdminSistema):
    def get(self, request):
        filtros = self.leer(s.FiltroCuentasSerializer, request.query_params)
        return self.responder(administracion.listar(**filtros), "Cuentas encontradas.")


class BloquearCuentaView(_DeAdminSistema):
    def post(self, request, usuario_id):
        self.leer(s.VacioSerializer, request.data)
        administracion.bloquear(request.user, usuario_id)
        return self.responder({}, "Cuenta bloqueada.")


class DesbloquearCuentaView(_DeAdminSistema):
    def post(self, request, usuario_id):
        self.leer(s.VacioSerializer, request.data)
        administracion.desbloquear(request.user, usuario_id)
        return self.responder({}, "Cuenta desbloqueada.")


class SustituirAdministradorView(_DeAdminSistema):
    def post(self, request, usuario_id):
        datos = self.leer(s.SustitucionSerializer, request.data)
        return self.responder(sustitucion.sustituir(request.user, usuario_id, **datos), "Administrador sustituido.")
