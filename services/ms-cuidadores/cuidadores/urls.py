from django.urls import path

from cuidadores.views import (
    AutorizacionDetailView,
    AutorizacionListView,
    AutorizacionRechazarView,
    AutorizacionRevocarView,
)

RUTA = "api/v1/cuidadores/autorizaciones/"

urlpatterns = [
    path(RUTA, AutorizacionListView.as_view(), name="autorizacion-list"),
    path(f"{RUTA}<int:pk>/", AutorizacionDetailView.as_view(), name="autorizacion-detail"),
    path(f"{RUTA}<int:pk>/rechazar/", AutorizacionRechazarView.as_view(), name="autorizacion-rechazar"),
    path(f"{RUTA}<int:pk>/revocar/", AutorizacionRevocarView.as_view(), name="autorizacion-revocar"),
]
