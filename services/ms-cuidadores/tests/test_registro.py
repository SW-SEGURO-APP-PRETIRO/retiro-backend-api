import pytest
from django.core.exceptions import ValidationError

from cuidadores import services
from cuidadores.models import Cuidador
from cuidadores.services import asegurar_titular, registrar_fijo, registrar_temporal
from tests.conftest import OTRO_PLANTEL, PLANTEL, actor, cedula, imagen, subida

pytestmark = pytest.mark.django_db
ambos = pytest.mark.parametrize("registrar", [registrar_fijo, registrar_temporal])


@ambos
def test_registra_con_foto_cifrada_y_sin_perfil(registrar, datos, almacen):
    nuevo = registrar(actor(), **datos)
    nuevo.refresh_from_db()
    assert nuevo.tipo == ("FIJO" if registrar is registrar_fijo else "TEMPORAL")
    assert (nuevo.institucion_id, nuevo.perfil_id, nuevo.es_titular) == (PLANTEL, None, False)
    assert list(almacen.objetos) == [nuevo.foto_documento_key]
    assert nuevo.cedula not in nuevo.foto_documento_key
    assert b"PNG" not in almacen.objetos[nuevo.foto_documento_key][:8]


@ambos
@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "ADMIN_ESCOLAR", "GUARDIA", "CUIDADOR_FIJO"])
def test_solo_un_padre_registra(registrar, rol, datos, almacen):
    with pytest.raises(services.PermisoDenegado):
        registrar(actor(rol=rol), **datos)
    assert not almacen.objetos


@ambos
@pytest.mark.parametrize("step_up", [False, None, "true"])
def test_exige_step_up(registrar, step_up, datos):
    with pytest.raises(services.ReautenticacionRequerida):
        registrar(actor(step_up=step_up), **datos)


@ambos
def test_exige_plantel_en_el_token(registrar, datos):
    with pytest.raises(services.PermisoDenegado):
        registrar(actor(institucion_id=None), **datos)


@ambos
@pytest.mark.parametrize(
    ("campo", "valor"),
    [("cedula", "1700000000"), ("cedula", ""), ("nombres", "  "), ("apellidos", ""), ("nombres", "a" * 101)],
)
def test_datos_invalidos(registrar, campo, valor, datos, almacen):
    with pytest.raises(ValidationError) as error:
        registrar(actor(), **{**datos, campo: valor})
    assert list(error.value.message_dict) == [campo]
    assert not almacen.objetos


@ambos
def test_foto_invalida_no_registra(registrar, datos, almacen):
    with pytest.raises(ValidationError):
        registrar(actor(), **{**datos, "foto": subida(imagen(formato="JPEG"))})
    assert not almacen.objetos and not Cuidador.objects.exists()


def test_fijo_existente_se_reutiliza_sin_cambios(datos, almacen):
    primero = registrar_fijo(actor(), **datos)
    segundo = registrar_fijo(actor(), **{**datos, "nombres": "Otra", "foto": subida()})
    segundo.refresh_from_db()
    assert segundo.pk == primero.pk
    assert (segundo.nombres, segundo.foto_documento_key) == ("Rosa", primero.foto_documento_key)
    assert len(almacen.objetos) == 1


def test_fijo_no_se_comparte_entre_planteles(datos):
    uno = registrar_fijo(actor(), **datos)
    otro = registrar_fijo(actor(institucion_id=OTRO_PLANTEL), **{**datos, "foto": subida()})
    assert uno.pk != otro.pk


def test_fijo_sin_foto_recibe_la_nueva(datos, almacen):
    primero = registrar_fijo(actor(), **datos)
    almacen.eliminar(primero.foto_documento_key)
    Cuidador.objects.update(foto_documento_key="")
    segundo = registrar_fijo(actor(), **{**datos, "foto": subida()})
    assert segundo.pk == primero.pk
    assert list(almacen.objetos) == [segundo.foto_documento_key]


def test_cada_temporal_es_una_fila(datos):
    uno = registrar_temporal(actor(), **datos)
    otro = registrar_temporal(actor(), **{**datos, "foto": subida()})
    assert uno.pk != otro.pk


@ambos
def test_si_falla_la_base_se_borra_la_foto(registrar, datos, almacen, monkeypatch):
    def fallar(*args, **kwargs):
        raise RuntimeError("base caída")

    monkeypatch.setattr(Cuidador, "save", fallar)
    with pytest.raises(RuntimeError):
        registrar(actor(), **datos)
    assert not almacen.objetos


@ambos
def test_si_falla_el_almacen_no_queda_registro(registrar, datos):
    class Caido:
        def guardar(self, key, data):
            raise ConnectionError

    with pytest.raises(ConnectionError):
        registrar(actor(), **{**datos, "almacen": Caido()})
    assert not Cuidador.objects.exists()


def test_si_otro_padre_se_adelanta_devuelve_el_mismo_fijo(datos, almacen, monkeypatch):
    original = services._guardar_con_foto

    def adelantarse(cuidador, cifrada, destino):
        Cuidador.objects.create(
            institucion_id=PLANTEL, tipo="FIJO", cedula=cuidador.cedula, nombres="Ana", apellidos="Mena"
        )
        original(cuidador, cifrada, destino)

    monkeypatch.setattr(services, "_guardar_con_foto", adelantarse)
    assert registrar_fijo(actor(), **datos).nombres == "Ana"
    assert Cuidador.objects.count() == 1
    assert not almacen.objetos


TITULAR = {"institucion_id": PLANTEL, "perfil_id": 3, "cedula": cedula(1), "nombres": "Luis", "apellidos": "Mena"}


def test_titular_se_crea_una_vez_y_sin_foto():
    uno = asegurar_titular(**TITULAR)
    assert asegurar_titular(**TITULAR).pk == uno.pk
    assert (uno.es_titular, uno.tipo, uno.perfil_id, uno.foto_documento_key) == (True, "FIJO", 3, "")


def test_titular_valida_la_cedula():
    with pytest.raises(ValidationError):
        asegurar_titular(**{**TITULAR, "cedula": "123"})


def test_un_padre_puede_ser_ademas_cuidador_fijo_de_otro(datos):
    titular = asegurar_titular(**TITULAR)
    assert registrar_fijo(actor(), **datos).pk != titular.pk
