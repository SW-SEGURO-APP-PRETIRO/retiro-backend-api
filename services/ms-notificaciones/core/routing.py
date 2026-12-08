from django.urls import re_path

from core.consumers import NotificacionesConsumer

websocket_urlpatterns = [
    re_path(r"^ws/notificaciones/$", NotificacionesConsumer.as_asgi()),
]
