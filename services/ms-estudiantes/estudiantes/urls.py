from django.urls import path

from estudiantes.views import (
    EstudianteDetailView,
    EstudianteFotoDocumentoView,
    EstudianteListCreateView,
    EstudiantesSinRepresentanteView,
    RelacionDetailView,
    RelacionListCreateView,
    RelacionRevocarView,
)
from estudiantes.views_internas import FichaInternaView

urlpatterns = [
    path("api/v1/estudiantes/", EstudianteListCreateView.as_view(), name="estudiante-list-create"),
    path(
        "api/v1/estudiantes/sin-representante/",
        EstudiantesSinRepresentanteView.as_view(),
        name="estudiantes-sin-representante",
    ),
    path(
        "api/v1/estudiantes/relaciones-padre-estudiante/",
        RelacionListCreateView.as_view(),
        name="relacion-list-create",
    ),
    path(
        "api/v1/estudiantes/relaciones-padre-estudiante/<int:pk>/",
        RelacionDetailView.as_view(),
        name="relacion-detail",
    ),
    path(
        "api/v1/estudiantes/relaciones-padre-estudiante/<int:pk>/revocar/",
        RelacionRevocarView.as_view(),
        name="relacion-revocar",
    ),
    path(
        "api/v1/estudiantes/internos/<int:pk>/ficha/",
        FichaInternaView.as_view(),
        name="estudiante-ficha-interna",
    ),
    path("api/v1/estudiantes/<int:pk>/", EstudianteDetailView.as_view(), name="estudiante-detail"),
    path(
        "api/v1/estudiantes/<int:pk>/foto-documento/",
        EstudianteFotoDocumentoView.as_view(),
        name="estudiante-foto-documento",
    ),
]
