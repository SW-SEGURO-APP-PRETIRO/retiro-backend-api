from django.urls import path

from chat.views import ConectadosView, ContactosView, LeidoView, MensajesGeneralView, MensajesView, SalasView

urlpatterns = [
    path("salas/", SalasView.as_view(), name="salas"),
    path("salas/general/", MensajesGeneralView.as_view(), name="sala-general"),
    path("salas/<int:sala_id>/mensajes/", MensajesView.as_view(), name="sala-mensajes"),
    path("mensajes/<int:mensaje_id>/leido/", LeidoView.as_view(), name="mensaje-leido"),
    path("contactos/", ContactosView.as_view(), name="contactos"),
    path("conectados/", ConectadosView.as_view(), name="conectados"),
]
