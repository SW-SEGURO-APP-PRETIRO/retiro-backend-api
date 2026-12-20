from django.urls import path

from cuidadores.views import (
    AutorizacionAprobarView,
    AutorizacionDetailView,
    AutorizacionListView,
    AutorizacionRechazarView,
    AutorizacionRevocarView,
    SolicitudFijoView,
    TemporalView,
    TitularInternoView,
)

RUTA = "api/v1/cuidadores/autorizaciones/"

urlpatterns = [
    path(RUTA, AutorizacionListView.as_view(), name="autorizacion-list"),
    path(f"{RUTA}fijos/", SolicitudFijoView.as_view(), name="autorizacion-fijo"),
    path(f"{RUTA}temporales/", TemporalView.as_view(), name="autorizacion-temporal"),
    path(f"{RUTA}<int:pk>/", AutorizacionDetailView.as_view(), name="autorizacion-detail"),
    path(f"{RUTA}<int:pk>/aprobar/", AutorizacionAprobarView.as_view(), name="autorizacion-aprobar"),
    path(f"{RUTA}<int:pk>/rechazar/", AutorizacionRechazarView.as_view(), name="autorizacion-rechazar"),
    path(f"{RUTA}<int:pk>/revocar/", AutorizacionRevocarView.as_view(), name="autorizacion-revocar"),
    path("api/v1/cuidadores/internos/titulares/", TitularInternoView.as_view(), name="titular-interno"),
]
