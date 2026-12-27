"""GET /api/v1/identidades/perfiles/<id>/: nombre y membresía de un perfil en el plantel del token."""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from identidades import services
from tests.conftest import OTRO_PLANTEL, PLANTEL, actor, crear_membresia, crear_perfil
from tests.test_api import cliente, redis_falso, token  # noqa: F401

pytestmark = pytest.mark.django_db
# `redis_falso` es autouse: basta con importarla. pyflakes no lee `noqa`, pero sí `__all__`.
__all__ = ["redis_falso"]

PERFILES = "/api/v1/identidades/perfiles/"
OTROS_ROLES = ["PADRE", "GUARDIA", "CUIDADOR_FIJO", "ADMIN_SISTEMA"]


def ruta(perfil_id: int) -> str:
    return f"{PERFILES}{perfil_id}/"


def crear_padre(usuario_id=20, institucion_id=PLANTEL, **membresia):
    perfil = crear_perfil(
        usuario_id, nombres="Luis", apellidos="Mora", telefono="0991234567", foto_documento_key="perfiles/20.enc"
    )
    return perfil, crear_membresia(usuario_id, "PADRE", institucion_id=institucion_id, **membresia)


def es_padre_del_plantel(data: dict, perfil_id: int, institucion_id: int) -> bool:
    """Copia del criterio de `padre_pertenece_a_institucion` de ms-estudiantes, sin importar su código."""
    membresia = data.get("membresia") if isinstance(data.get("membresia"), dict) else data
    return (
        data.get("id") == perfil_id
        and membresia.get("institucion_id") == institucion_id
        and membresia.get("rol") == "PADRE"
        and membresia.get("estado") == "ACTIVA"
    )


def actor_de_rol(rol: str):
    return actor(usuario_id=99, rol=rol, institucion_id=None if rol == "ADMIN_SISTEMA" else PLANTEL)


# --- Servicio: permisos ---


def test_servicio_devuelve_perfil_y_membresia_sin_step_up(admin):
    perfil, membresia = crear_padre()
    resultado = services.perfil_en_plantel(actor(step_up=False), perfil.pk)
    assert (resultado.pk, resultado.membresia.pk) == (perfil.pk, membresia.pk)


@pytest.mark.parametrize("rol", OTROS_ROLES)
def test_servicio_niega_a_otros_roles(admin, rol):
    perfil, _ = crear_padre()
    # Aunque la cuenta que pregunta tenga ese rol activo en el plantel.
    if rol != "ADMIN_SISTEMA":
        crear_membresia(99, rol if rol != "GUARDIA" else "CUIDADOR_FIJO")
    with pytest.raises(services.PermisoDenegado):
        services.perfil_en_plantel(actor_de_rol(rol), perfil.pk)


def test_servicio_niega_a_admin_sin_plantel(admin):
    perfil, _ = crear_padre()
    with pytest.raises(services.PermisoDenegado):
        services.perfil_en_plantel(actor(institucion_id=None), perfil.pk)


def test_servicio_niega_a_admin_desactivado(admin):
    perfil, _ = crear_padre()
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    with pytest.raises(services.PermisoDenegado):
        services.perfil_en_plantel(actor(usuario_id=11), perfil.pk)


def test_servicio_niega_a_admin_de_otro_plantel(admin):
    perfil, _ = crear_padre()
    crear_membresia(11, "ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    with pytest.raises(services.PermisoDenegado):
        services.perfil_en_plantel(actor(usuario_id=11), perfil.pk)


# --- Servicio: qué perfil y qué membresía ---


def test_servicio_perfil_inexistente(admin):
    with pytest.raises(services.PerfilNoEncontrado):
        services.perfil_en_plantel(actor(), 999999)


def test_servicio_perfil_de_otro_plantel(admin):
    perfil, _ = crear_padre(institucion_id=OTRO_PLANTEL)
    with pytest.raises(services.PerfilNoEncontrado):
        services.perfil_en_plantel(actor(), perfil.pk)


def test_servicio_perfil_sin_ninguna_membresia(admin):
    perfil = crear_perfil(20)
    with pytest.raises(services.PerfilNoEncontrado):
        services.perfil_en_plantel(actor(), perfil.pk)


def test_servicio_prefiere_la_activa_aunque_no_sea_la_mas_reciente(admin):
    crear_perfil(20)
    activa = crear_membresia(20, "CUIDADOR_FIJO")
    crear_membresia(20, "PADRE", estado="INACTIVA")
    perfil_id = services.PerfilPersona.objects.get(usuario_id=20).pk
    assert services.perfil_en_plantel(actor(), perfil_id).membresia.pk == activa.pk


def test_servicio_sin_activa_trae_la_de_pk_mayor(admin):
    perfil = crear_perfil(20)
    # La primera tiene fecha posterior: manda el pk, no `asignada_en`.
    crear_membresia(20, "CUIDADOR_FIJO", estado="INACTIVA", asignada_en=timezone.now() + timedelta(days=1))
    ultima = crear_membresia(20, "PADRE", estado="INACTIVA")
    assert services.perfil_en_plantel(actor(), perfil.pk).membresia.pk == ultima.pk


def test_servicio_ignora_la_activa_de_otro_plantel(admin):
    perfil, propia = crear_padre(estado="INACTIVA")
    crear_membresia(20, "PADRE", institucion_id=OTRO_PLANTEL)
    assert services.perfil_en_plantel(actor(), perfil.pk).membresia.pk == propia.pk


def test_servicio_usa_tres_consultas_con_varias_filas(admin, django_assert_num_queries):
    perfil, _ = crear_padre()
    crear_membresia(20, "CUIDADOR_FIJO", estado="INACTIVA")
    crear_membresia(20, "PADRE", institucion_id=OTRO_PLANTEL)
    for usuario_id in range(30, 35):
        crear_perfil(usuario_id)
        crear_membresia(usuario_id, "ADMIN_ESCOLAR")
    with django_assert_num_queries(3):  # administradores activos, perfil y membresía
        services.perfil_en_plantel(actor(), perfil.pk)


# --- HTTP: autenticación y permisos ---


def test_http_sin_token_responde_401(admin):
    perfil, _ = crear_padre()
    respuesta = APIClient().get(ruta(perfil.pk))
    assert respuesta.status_code == 401
    assert set(respuesta.json()) == {"detalle"}


@pytest.mark.parametrize("claims", [{"token_type": "refresh"}, {"exp": 1}, {"sub": "abc"}])
def test_http_token_invalido_responde_401(admin, claims):
    perfil, _ = crear_padre()
    assert cliente(**claims).get(ruta(perfil.pk)).status_code == 401


def test_http_firma_alterada_responde_401(admin):
    perfil, _ = crear_padre()
    cabecera, cuerpo, firma = token().split(".")
    alterada = ("A" if firma[0] != "A" else "B") + firma[1:]
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {cabecera}.{cuerpo}.{alterada}")
    assert api.get(ruta(perfil.pk)).status_code == 401


def test_http_token_revocado_responde_401(admin, request):
    perfil, _ = crear_padre()
    request.getfixturevalue("redis_falso").revocados.add("cerrado")
    assert cliente(jti="cerrado").get(ruta(perfil.pk)).status_code == 401


@pytest.mark.parametrize("rol", OTROS_ROLES)
def test_http_otros_roles_reciben_403_exista_o_no_el_perfil(admin, rol):
    perfil, _ = crear_padre()
    api = cliente(usuario_id=99, rol=rol, institucion_id=None if rol == "ADMIN_SISTEMA" else PLANTEL)
    for perfil_id in (perfil.pk, 999999):
        respuesta = api.get(ruta(perfil_id))
        assert respuesta.status_code == 403
        assert set(respuesta.json()) == {"detalle"}


def test_http_admin_desactivado_con_token_vigente_responde_403(admin):
    perfil, _ = crear_padre()
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    assert cliente(usuario_id=11).get(ruta(perfil.pk)).status_code == 403


@pytest.mark.parametrize("step_up", [False, True])
def test_http_admin_activo_recibe_200_con_o_sin_step_up(admin, step_up):
    perfil, _ = crear_padre()
    assert cliente(step_up=step_up).get(ruta(perfil.pk)).status_code == 200


# --- HTTP: respuesta ---


def test_http_200_trae_solo_los_campos_acordados(admin):
    perfil, membresia = crear_padre()
    respuesta = cliente().get(ruta(perfil.pk))
    assert respuesta.status_code == 200
    # La igualdad exacta también garantiza que no van cédula, teléfono ni foto.
    assert respuesta.json() == {
        "id": perfil.pk,
        "usuario_id": 20,
        "nombres": "Luis",
        "apellidos": "Mora",
        "membresia": {"id": membresia.pk, "institucion_id": PLANTEL, "rol": "PADRE", "estado": "ACTIVA"},
    }
    texto = respuesta.content.decode()
    for secreto in (perfil.cedula, perfil.telefono, perfil.foto_documento_key):
        assert secreto not in texto


def test_http_el_plantel_sale_del_token_y_no_de_la_url(admin):
    perfil, _ = crear_padre(institucion_id=OTRO_PLANTEL)
    assert cliente().get(ruta(perfil.pk), {"institucion_id": OTRO_PLANTEL}).status_code == 404


def test_http_404_identico_para_inexistente_y_ajeno(admin):
    ajeno, _ = crear_padre(institucion_id=OTRO_PLANTEL)
    api = cliente()
    de_otro_plantel = api.get(ruta(ajeno.pk))
    inexistente = api.get(ruta(999999))
    assert de_otro_plantel.status_code == inexistente.status_code == 404
    assert de_otro_plantel.content == inexistente.content
    assert set(inexistente.json()) == {"detalle"}


def test_http_id_fuera_de_rango_responde_404(admin):
    assert cliente().get(ruta(2**70)).status_code == 404


# --- HTTP: criterio de ms-estudiantes y consultas ---


@pytest.mark.parametrize(
    "rol, estado, esperado",
    [("PADRE", "ACTIVA", True), ("PADRE", "INACTIVA", False), ("CUIDADOR_FIJO", "ACTIVA", False)],
)
def test_http_respuesta_sirve_al_criterio_de_ms_estudiantes(admin, rol, estado, esperado):
    perfil = crear_perfil(20)
    crear_membresia(20, rol, estado=estado)
    respuesta = cliente(step_up=False).get(ruta(perfil.pk))
    assert respuesta.status_code == 200
    assert es_padre_del_plantel(respuesta.json(), perfil.pk, PLANTEL) is esperado


def test_http_criterio_de_ms_estudiantes_con_padre_activo_y_otra_membresia_posterior(admin):
    perfil, _ = crear_padre()
    crear_membresia(20, "CUIDADOR_FIJO", estado="INACTIVA")
    assert es_padre_del_plantel(cliente().get(ruta(perfil.pk)).json(), perfil.pk, PLANTEL)


def test_http_usa_tres_consultas(admin, django_assert_num_queries):
    perfil, _ = crear_padre()
    crear_membresia(20, "CUIDADOR_FIJO", estado="INACTIVA")
    for usuario_id in range(30, 35):
        crear_perfil(usuario_id)
        crear_membresia(usuario_id, "ADMIN_ESCOLAR")
    api = cliente()
    with django_assert_num_queries(3):
        assert api.get(ruta(perfil.pk)).status_code == 200
