from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

import shared.openapi_extensions  # noqa: F401 - registra el esquema de seguridad JWT (BE-4.7)
from core.views import health
from shared.metricas import rutas_metricas

urlpatterns = [
    path("health", health),
    *rutas_metricas(),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema")),
    path("", include("core.urls")),
]
