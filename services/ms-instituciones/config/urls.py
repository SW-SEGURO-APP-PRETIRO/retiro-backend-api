from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from instituciones.views import health
from shared.metricas import rutas_metricas

urlpatterns = [
    path("health", health),
    *rutas_metricas(),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("", include("instituciones.urls")),
]
