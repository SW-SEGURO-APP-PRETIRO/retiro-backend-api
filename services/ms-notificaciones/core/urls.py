from django.urls import path

from core.views import (
    ContactosChatView,
    DispositivoFCMView,
    MarcarLeidaView,
    MarcarMensajeLeidoView,
    MarcarTodasLeidasView,
    NotificacionListView,
    SalaChatListCreateView,
    SalaGeneralMensajesView,
    SalaMensajesView,
    UsuariosConectadosView,
)

urlpatterns = [
    path("api/v1/notificaciones/", NotificacionListView.as_view(), name="notificacion-list"),
    path("api/v1/notificaciones/leidas/", MarcarTodasLeidasView.as_view(), name="notificacion-marcar-todas-leidas"),
    path("api/v1/notificaciones/<int:notificacion_id>/leida/", MarcarLeidaView.as_view(), name="notificacion-marcar-leida"),
    path("api/v1/notificaciones/dispositivos-fcm/", DispositivoFCMView.as_view(), name="notificacion-dispositivo-fcm"),

    path("api/v1/chat/salas/", SalaChatListCreateView.as_view(), name="chat-salas"),
    path("api/v1/chat/salas/general/", SalaGeneralMensajesView.as_view(), name="chat-sala-general"),
    path("api/v1/chat/salas/<int:sala_id>/mensajes/", SalaMensajesView.as_view(), name="chat-sala-mensajes"),
    path("api/v1/chat/mensajes/<int:mensaje_id>/leido/", MarcarMensajeLeidoView.as_view(), name="chat-mensaje-leido"),
    path("api/v1/chat/contactos/", ContactosChatView.as_view(), name="chat-contactos"),
    path("api/v1/chat/conectados/", UsuariosConectadosView.as_view(), name="chat-conectados"),
]
