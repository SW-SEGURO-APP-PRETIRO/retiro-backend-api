from django.urls import path

from core.views import AuditoriaListView

urlpatterns = [
    path("api/v1/auditoria/", AuditoriaListView.as_view(), name="auditoria-list"),
]
