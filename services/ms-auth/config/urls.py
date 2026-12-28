from django.urls import path

from cuentas import views, views_internas as internas
from shared.metricas import rutas_metricas

RUTA = "api/v1/auth/"

urlpatterns = [
    path("health", views.health),
    *rutas_metricas(),
    path(f"{RUTA}ingresar/", views.IngresarView.as_view()),
    path(f"{RUTA}refresh/", views.RefrescarView.as_view()),
    path(f"{RUTA}cerrar-sesion/", views.CerrarSesionView.as_view()),
    path(f"{RUTA}reautenticar/", views.ReautenticarView.as_view()),
    path(f"{RUTA}cambiar-contrasena-temporal/", views.CambiarTemporalView.as_view()),
    path(f"{RUTA}enrolar-totp/", views.EnrolarView.as_view()),
    path(f"{RUTA}confirmar-enrolamiento/", views.ConfirmarEnrolamientoView.as_view()),
    path(f"{RUTA}solicitar-recuperacion/", views.SolicitarRecuperacionView.as_view()),
    path(f"{RUTA}confirmar-recuperacion/", views.ConfirmarRecuperacionView.as_view()),
    path(f"{RUTA}cuentas/", views.CuentasView.as_view()),
    path(f"{RUTA}cuentas/<int:usuario_id>/bloquear/", views.BloquearCuentaView.as_view()),
    path(f"{RUTA}cuentas/<int:usuario_id>/desbloquear/", views.DesbloquearCuentaView.as_view()),
    path(f"{RUTA}cuentas/<int:usuario_id>/sustituir/", views.SustituirAdministradorView.as_view()),
    path(f"{RUTA}internos/postulantes/", internas.PostulantesView.as_view()),
    path(f"{RUTA}internos/postulantes/<int:institucion_id>/<str:accion>/", internas.AccionPostulanteView.as_view()),
    path(f"{RUTA}internos/cuentas/", internas.CuentasView.as_view()),
    path(f"{RUTA}internos/cuentas/<int:usuario_id>/activar/", internas.ActivarCuentaView.as_view()),
]
