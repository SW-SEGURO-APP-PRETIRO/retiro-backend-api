from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from chat.views import health
from shared.metricas import rutas_metricas

urlpatterns = [
    path("health", health),
    *rutas_metricas(),
    path("schema/", SpectacularAPIView.as_view(permission_classes=[]), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema", permission_classes=[])),
    path("api/v1/chat/", include("chat.urls")),
]
