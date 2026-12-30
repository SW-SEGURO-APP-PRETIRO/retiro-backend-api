from django.urls import path

from core.views import (
    DispositivoFCMView,
    MarcarLeidaView,
    MarcarTodasLeidasView,
    NotificacionListView,
)

urlpatterns = [
    path("api/v1/notificaciones/", NotificacionListView.as_view(), name="notificacion-list"),
    path("api/v1/notificaciones/leidas/", MarcarTodasLeidasView.as_view(), name="notificacion-marcar-todas-leidas"),
    path("api/v1/notificaciones/<int:notificacion_id>/leida/", MarcarLeidaView.as_view(), name="notificacion-marcar-leida"),
    path("api/v1/notificaciones/dispositivos-fcm/", DispositivoFCMView.as_view(), name="notificacion-dispositivo-fcm"),
]
