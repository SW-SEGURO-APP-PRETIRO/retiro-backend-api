"""Alta de otro administrador escolar del mismo plantel (BE-1.9). Los dobles están en conftest.py."""
import pytest
from rest_framework.test import APIClient

from identidades import almacen, altas
from identidades.errores import ServicioNoDisponible
from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import ConflictoMembresia
from tests.conftest import CUENTA, OTRO_PLANTEL, PLANTEL, cedula, crear_membresia, crear_perfil
from tests.test_altas import CORREO, OTROS_DATOS, nada_guardado, persona
from tests.test_api import URL as MEMBRESIAS
from tests.test_api import cliente, redis_falso  # noqa: F401

pytestmark = pytest.mark.django_db
# `redis_falso` es autouse: basta con importarla. pyflakes no lee `noqa`, pero sí `__all__`.
__all__ = ["redis_falso"]

ADMINISTRADORES = "/api/v1/identidades/administradores/"


def alta_de_administrador(api=None, **cambios):
    return (api or cliente()).post(ADMINISTRADORES, persona(**cambios), format="json")


def desactivar(api, membresia):
    return api.post(f"{MEMBRESIAS}{membresia.pk}/desactivar/")


def administradores_activos():
    return MembresiaInstitucion.objects.filter(institucion_id=PLANTEL, rol="ADMIN_ESCOLAR", estado="ACTIVA")


@pytest.fixture
def nuevo(admin, auth, fotos):
    """Deja dos administradores activos: el original (cuenta 10) y el nuevo (CUENTA)."""
    assert alta_de_administrador().status_code == 201
    return MembresiaInstitucion.objects.get(usuario_id=CUENTA)


# --- Alta ---


def test_alta_crea_un_administrador_activo_sin_foto(admin, auth, fotos):
    respuesta = alta_de_administrador(telefono="0991234567")
    assert respuesta.status_code == 201
    cuerpo = respuesta.json()

    perfil = PerfilPersona.objects.get(usuario_id=CUENTA)
    assert (perfil.cedula, perfil.telefono, perfil.foto_documento_key) == (cedula(20), "0991234567", "")
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    assert (membresia.rol, membresia.estado, membresia.institucion_id) == ("ADMIN_ESCOLAR", "ACTIVA", PLANTEL)
    assert (cuerpo["id"], cuerpo["perfil_id"], cuerpo["rol"]) == (membresia.pk, perfil.pk, "ADMIN_ESCOLAR")
    assert cuerpo["clave_temporal"] == "ENVIADA"
    assert CORREO not in respuesta.content.decode()
    assert fotos.guardadas == [] and fotos.objetos == {}
    assert auth.llamadas == [("crear", CORREO), ("activar", CUENTA)]


def test_no_necesita_minio_ni_fernet(admin, auth, settings):
    settings.FERNET_KEY = ""
    almacen.usar(almacen.AlmacenSinConfigurar())
    assert alta_de_administrador().status_code == 201


@pytest.mark.parametrize(
    "extra",
    [
        {"institucion_id": OTRO_PLANTEL, "rol": "PADRE", "usuario_id": 999},
        {"foto_documento": "no-es-una-foto"},
        {"puerta_id": 3, "hora_inicio": "07:00", "hora_fin": "14:00", "dias_semana": [1, 2]},
        {"puerta_id": -1, "hora_inicio": "x", "hora_fin": "x", "dias_semana": [9]},
    ],
    ids=["plantel_rol_cuenta", "foto", "jornada", "jornada_invalida"],
)
def test_los_campos_ajenos_se_ignoran(admin, auth, fotos, extra):
    assert alta_de_administrador(**extra).status_code == 201
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    assert (membresia.institucion_id, membresia.rol) == (PLANTEL, "ADMIN_ESCOLAR")
    assert (membresia.puerta_id, membresia.hora_inicio, membresia.hora_fin, membresia.dias_semana) == (
        None, None, None, "",
    )
    assert PerfilPersona.objects.get(usuario_id=CUENTA).foto_documento_key == ""
    assert not MembresiaInstitucion.objects.filter(usuario_id=999).exists()
    assert fotos.guardadas == []


# --- El plantel no se queda sin administrador ---


def test_con_dos_administradores_el_nuevo_puede_desactivarse(admin, nuevo):
    assert administradores_activos().count() == 2
    assert desactivar(cliente(usuario_id=CUENTA), nuevo).status_code == 200
    original = MembresiaInstitucion.objects.get(usuario_id=10)
    assert desactivar(cliente(), original).status_code == 409
    assert list(administradores_activos()) == [original]


def test_el_original_puede_desactivar_al_nuevo_pero_no_quedarse_sin_administradores(admin, nuevo):
    assert desactivar(cliente(), nuevo).status_code == 200
    original = MembresiaInstitucion.objects.get(usuario_id=10)
    assert desactivar(cliente(), original).status_code == 409
    assert list(administradores_activos()) == [original]
    # El desactivado conserva su token, pero ya no administra.
    assert alta_de_administrador(cliente(usuario_id=CUENTA), numero=22).status_code == 403


def test_el_nuevo_puede_desactivar_al_original_y_queda_como_unico(admin, nuevo):
    original = MembresiaInstitucion.objects.get(usuario_id=10)
    api = cliente(usuario_id=CUENTA)
    assert desactivar(api, original).status_code == 200
    assert desactivar(api, nuevo).status_code == 409
    assert list(administradores_activos()) == [nuevo]


def test_el_nuevo_puede_dar_de_alta_a_otro_administrador(admin, nuevo, auth):
    auth.usuario_id = CUENTA + 1
    auth.llamadas.clear()
    respuesta = alta_de_administrador(cliente(usuario_id=CUENTA), numero=22, correo="tercero@example.com")
    assert respuesta.status_code == 201
    assert auth.llamadas == [("crear", "tercero@example.com"), ("activar", CUENTA + 1)]
    assert administradores_activos().count() == 3


# --- Permisos ---


def test_sin_step_up_responde_403(admin, auth, fotos):
    assert alta_de_administrador(cliente(step_up=False)).status_code == 403
    assert auth.llamadas == []
    nada_guardado(fotos)


@pytest.mark.parametrize("rol", ["PADRE", "GUARDIA", "CUIDADOR_FIJO", "ADMIN_SISTEMA"])
def test_otros_roles_reciben_403(admin, auth, fotos, rol):
    # La cuenta que pregunta tiene ese rol activo en el plantel: no basta con pertenecer a él.
    jornada = {"puerta_id": 1, "hora_inicio": "07:00", "hora_fin": "14:00", "dias_semana": "1"}
    if rol != "ADMIN_SISTEMA":
        crear_membresia(99, rol, **(jornada if rol == "GUARDIA" else {}))
    api = cliente(usuario_id=99, rol=rol, institucion_id=None if rol == "ADMIN_SISTEMA" else PLANTEL)
    assert alta_de_administrador(api).status_code == 403
    assert auth.llamadas == []
    nada_guardado(fotos)


def test_administrador_inactivo_recibe_403(admin, auth, fotos):
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    assert alta_de_administrador(cliente(usuario_id=11)).status_code == 403
    assert auth.llamadas == []
    nada_guardado(fotos)


def test_sin_token_responde_401(auth, fotos):
    assert alta_de_administrador(APIClient()).status_code == 401
    assert auth.llamadas == []


# --- Conflictos y fallos ---


def test_correo_con_cuenta_responde_409(admin, auth, fotos):
    auth.fallos["crear"] = ConflictoMembresia("El correo ya tiene una cuenta.")
    assert alta_de_administrador().status_code == 409
    assert auth.llamadas == [("crear", CORREO)]
    nada_guardado(fotos)


def test_cedula_de_otra_persona_responde_409_sin_llamar_a_ms_auth(admin, auth, fotos):
    crear_perfil(30, cedula=cedula(20))
    assert alta_de_administrador().status_code == 409
    assert auth.llamadas == []
    nada_guardado(fotos)


def test_cuenta_con_rol_activo_en_otro_plantel_responde_409(admin, auth, fotos):
    crear_membresia(CUENTA, "ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    assert alta_de_administrador().status_code == 409
    assert auth.llamadas == [("crear", CORREO)]
    assert not PerfilPersona.objects.filter(usuario_id=CUENTA).exists()
    assert not MembresiaInstitucion.objects.filter(usuario_id=CUENTA, institucion_id=PLANTEL).exists()


def test_si_activar_falla_repetir_igual_reenvia_y_con_otros_datos_no(admin, auth, fotos):
    auth.fallos["activar"] = ServicioNoDisponible()
    primera = alta_de_administrador()
    assert primera.status_code == 503
    assert primera.json() == {"detalle": altas.ClaveNoEnviada.mensaje}
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)

    auth.fallos.clear()
    auth.llamadas.clear()
    distinta = alta_de_administrador(nombres="Pedro")
    assert distinta.status_code == 409
    assert distinta.json() == OTROS_DATOS
    assert auth.llamadas == [("crear", CORREO)]

    auth.llamadas.clear()
    igual = alta_de_administrador()
    assert igual.status_code == 200
    assert (igual.json()["id"], igual.json()["clave_temporal"]) == (membresia.pk, "ENVIADA")
    assert auth.llamadas == [("crear", CORREO), ("activar", CUENTA)]
    assert MembresiaInstitucion.objects.filter(usuario_id=CUENTA).count() == 1


def test_publica_membresia_creada_al_confirmar(admin, auth, fotos, eventos, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks() as pendientes:
        assert alta_de_administrador().status_code == 201
    assert eventos == []
    for confirmar in pendientes:
        confirmar()
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    [evento] = eventos
    assert (evento["tipo"], evento["actor_id"], evento["institucion_id"]) == ("membresia.creada", 10, PLANTEL)
    assert evento["detalle"] == {"membresia_id": membresia.pk, "usuario_id": CUENTA, "rol": "ADMIN_ESCOLAR"}
