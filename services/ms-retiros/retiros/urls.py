from django.urls import path

from retiros.views import EstaticoView, EvidenciaView, RetirosView, RotarView, SesionView, ValidarView

urlpatterns = [
    path("api/v1/retiros/sesiones/", SesionView.as_view(), name="sesion-abrir"),
    path("api/v1/retiros/sesiones/<int:pk>/rotar/", RotarView.as_view(), name="sesion-rotar"),
    path("api/v1/retiros/pases/estaticos/", EstaticoView.as_view(), name="pase-estatico"),
    path("api/v1/retiros/validar/", ValidarView.as_view(), name="pase-validar"),
    path("api/v1/retiros/", RetirosView.as_view(), name="retiros"),
    path("api/v1/retiros/<int:pk>/evidencia/", EvidenciaView.as_view(), name="retiro-evidencia"),
]
