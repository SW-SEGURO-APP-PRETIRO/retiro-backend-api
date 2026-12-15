from django.urls import path

from identidades.views import (
    MembresiaDesactivarView,
    MembresiaDetailView,
    MembresiaListCreateView,
    MembresiaReactivarView,
    MiPerfilView,
)

urlpatterns = [
    path("api/v1/identidades/mi-perfil/", MiPerfilView.as_view(), name="mi-perfil"),
    path("api/v1/identidades/membresias/", MembresiaListCreateView.as_view(), name="membresia-list"),
    path("api/v1/identidades/membresias/<int:pk>/", MembresiaDetailView.as_view(), name="membresia-detail"),
    path(
        "api/v1/identidades/membresias/<int:pk>/desactivar/",
        MembresiaDesactivarView.as_view(),
        name="membresia-desactivar",
    ),
    path(
        "api/v1/identidades/membresias/<int:pk>/reactivar/",
        MembresiaReactivarView.as_view(),
        name="membresia-reactivar",
    ),
]
