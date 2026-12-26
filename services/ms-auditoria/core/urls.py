from django.urls import path

from core.views import AuditoriaListView, VerificarCadenaView

urlpatterns = [
    path("api/v1/auditoria/verificar/", VerificarCadenaView.as_view(), name="auditoria-verificar"),
    path("api/v1/auditoria/", AuditoriaListView.as_view(), name="auditoria-list"),
]
