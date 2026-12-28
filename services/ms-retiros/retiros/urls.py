from django.urls import path

from retiros.views import EstaticoView, RotarView, SesionView

urlpatterns = [
    path("api/v1/retiros/sesiones/", SesionView.as_view(), name="sesion-abrir"),
    path("api/v1/retiros/sesiones/<int:pk>/rotar/", RotarView.as_view(), name="sesion-rotar"),
    path("api/v1/retiros/pases/estaticos/", EstaticoView.as_view(), name="pase-estatico"),
]
