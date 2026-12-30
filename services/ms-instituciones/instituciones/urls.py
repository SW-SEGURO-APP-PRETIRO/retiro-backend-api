from django.urls import path

from instituciones.views import (
    AprobarInstitucionView,
    CursoDetailView,
    CursoListCreateView,
    InstitucionDetailView,
    InstitucionesPendientesView,
    InstitucionListCreateView,
    MiInstitucionView,
    NombreInstitucionInternoView,
    RetencionInstitucionInternoView,
    PuertaDetailView,
    PuertaListCreateView,
    ReactivarInstitucionView,
    RechazarInstitucionView,
    SuspenderInstitucionView,
)

urlpatterns = [
    path("api/v1/instituciones/", InstitucionListCreateView.as_view(), name="institucion-list-create"),
    path(
        "api/v1/instituciones/pendientes/",
        InstitucionesPendientesView.as_view(),
        name="instituciones-pendientes",
    ),
    path(
        "api/v1/instituciones/mi-institucion/",
        MiInstitucionView.as_view(),
        name="mi-institucion",
    ),
    path(
        "api/v1/instituciones/internos/<int:pk>/nombre/",
        NombreInstitucionInternoView.as_view(),
        name="institucion-interna-nombre",
    ),
    path(
        "api/v1/instituciones/internos/<int:pk>/retencion/",
        RetencionInstitucionInternoView.as_view(),
        name="institucion-interna-retencion",
    ),
    path("api/v1/instituciones/cursos/", CursoListCreateView.as_view(), name="curso-list-create"),
    path("api/v1/instituciones/cursos/<int:pk>/", CursoDetailView.as_view(), name="curso-detail"),
    path("api/v1/instituciones/puertas/", PuertaListCreateView.as_view(), name="puerta-list-create"),
    path("api/v1/instituciones/puertas/<int:pk>/", PuertaDetailView.as_view(), name="puerta-detail"),
    path("api/v1/instituciones/<int:pk>/", InstitucionDetailView.as_view(), name="institucion-detail"),
    path(
        "api/v1/instituciones/<int:pk>/aprobar/",
        AprobarInstitucionView.as_view(),
        name="institucion-aprobar",
    ),
    path(
        "api/v1/instituciones/<int:pk>/rechazar/",
        RechazarInstitucionView.as_view(),
        name="institucion-rechazar",
    ),
    path(
        "api/v1/instituciones/<int:pk>/suspender/",
        SuspenderInstitucionView.as_view(),
        name="institucion-suspender",
    ),
    path(
        "api/v1/instituciones/<int:pk>/reactivar/",
        ReactivarInstitucionView.as_view(),
        name="institucion-reactivar",
    ),
]
