from django.urls import path

from identidades.views import (
    MembresiaDesactivarView,
    MembresiaDetailView,
    MembresiaListCreateView,
    MembresiaReactivarView,
    MiPerfilView,
    PerfilEnPlantelView,
)
from identidades.views_altas import AltaAdministradorView, AltaCuidadorFijoView, AltaGuardiaView, AltaPadreView
from identidades.views_internas import (
    ContextoView,
    FotoPadreInternoView,
    MembresiasInternasView,
    PadreInternoView,
    PerfilesView,
    PerfilView,
    SustituirAdministradorView,
)

INTERNOS = "api/v1/identidades/internos/"

urlpatterns = [
    path("api/v1/identidades/mi-perfil/", MiPerfilView.as_view(), name="mi-perfil"),
    path("api/v1/identidades/perfiles/<int:pk>/", PerfilEnPlantelView.as_view(), name="perfil-en-plantel"),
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
    path(f"{INTERNOS}usuarios/<int:usuario_id>/contexto/", ContextoView.as_view(), name="contexto-interno"),
    path(f"{INTERNOS}perfiles/", PerfilesView.as_view(), name="perfiles-internos"),
    path(f"{INTERNOS}perfiles/<int:usuario_id>/", PerfilView.as_view(), name="perfil-interno"),
    path(f"{INTERNOS}padres/<int:perfil_id>/", PadreInternoView.as_view(), name="padre-interno"),
    path(
        f"{INTERNOS}padres/<int:perfil_id>/foto-documento/",
        FotoPadreInternoView.as_view(),
        name="foto-padre-interno",
    ),
    path(f"{INTERNOS}membresias/", MembresiasInternasView.as_view(), name="membresias-internas"),
    path(
        f"{INTERNOS}administradores/sustituir/",
        SustituirAdministradorView.as_view(),
        name="sustituir-administrador",
    ),
    path("api/v1/identidades/padres/", AltaPadreView.as_view(), name="alta-padre"),
    path("api/v1/identidades/guardias/", AltaGuardiaView.as_view(), name="alta-guardia"),
    path("api/v1/identidades/administradores/", AltaAdministradorView.as_view(), name="alta-administrador"),
    path("api/v1/identidades/cuidadores-fijos/", AltaCuidadorFijoView.as_view(), name="alta-cuidador-fijo"),
]
