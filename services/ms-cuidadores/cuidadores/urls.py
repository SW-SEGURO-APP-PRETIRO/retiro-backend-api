from django.urls import path

from cuidadores.views import (
    AutorizacionAprobarView,
    AutorizacionDetailView,
    AutorizacionListView,
    AutorizacionRechazarView,
    AutorizacionRevocarView,
    BloqueoDetailView,
    BloqueoLevantarView,
    BloqueoListView,
    SolicitudFijoView,
    TemporalView,
    TitularInternoView,
    VerificacionInternaView,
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
    path(
        "api/v1/cuidadores/internos/autorizaciones/<int:pk>/verificacion/",
        VerificacionInternaView.as_view(),
        name="verificacion-interna",
    ),
    path("api/v1/cuidadores/bloqueos/", BloqueoListView.as_view(), name="bloqueo-list"),
    path("api/v1/cuidadores/bloqueos/<int:pk>/", BloqueoDetailView.as_view(), name="bloqueo-detail"),
    path("api/v1/cuidadores/bloqueos/<int:pk>/levantar/", BloqueoLevantarView.as_view(), name="bloqueo-levantar"),
]
