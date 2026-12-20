import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from cuidadores import services
from cuidadores.models import CorreoPendiente, Cuidador
from cuidadores.services import CuentaNoCreada, activar_fijo, asegurar_titular, registrar_fijo, registrar_temporal
from tests.conftest import OTRO_PLANTEL, PLANTEL, actor, cedula, imagen, subida

pytestmark = pytest.mark.django_db
CORREO = "rosa.mena@example.com"


def fijo(quien, **datos):
    return registrar_fijo(quien, **{"correo": CORREO, **datos})


ambos = pytest.mark.parametrize("registrar", [fijo, registrar_temporal])


@ambos
def test_registra_con_foto_cifrada_y_sin_perfil(registrar, datos, almacen):
    nuevo = registrar(actor(), **datos)
    nuevo.refresh_from_db()
    assert nuevo.tipo == ("FIJO" if registrar is fijo else "TEMPORAL")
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
    primero = fijo(actor(), **datos)
    segundo = fijo(actor(), **{**datos, "nombres": "Otra", "foto": subida()})
    segundo.refresh_from_db()
    assert segundo.pk == primero.pk
    assert (segundo.nombres, segundo.foto_documento_key) == ("Rosa", primero.foto_documento_key)
    assert len(almacen.objetos) == 1


def test_fijo_no_se_comparte_entre_planteles(datos):
    uno = fijo(actor(), **datos)
    otro = fijo(actor(institucion_id=OTRO_PLANTEL), **{**datos, "foto": subida()})
    assert uno.pk != otro.pk


def test_fijo_sin_foto_recibe_la_nueva(datos, almacen):
    primero = fijo(actor(), **datos)
    almacen.eliminar(primero.foto_documento_key)
    Cuidador.objects.update(foto_documento_key="")
    segundo = fijo(actor(), **{**datos, "foto": subida()})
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
    assert fijo(actor(), **datos).nombres == "Ana"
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
    assert fijo(actor(), **datos).pk != titular.pk


# --- Correo pendiente y cuenta del fijo ---


class CuentasFalsas:
    def __init__(self, perfil_id=77):
        self.perfil_id = perfil_id
        self.llamadas = []

    def crear_cuenta_fijo(self, **datos):
        self.llamadas.append(datos)
        return str(self.perfil_id)  # puede llegar como texto


def correo_guardado(cuidador) -> str:
    pendiente = CorreoPendiente.objects.get(cuidador=cuidador)
    return Fernet(settings.FERNET_KEY).decrypt(pendiente.correo_cifrado.encode()).decode()


def test_el_correo_del_fijo_se_guarda_cifrado_y_aparte(datos):
    nuevo = fijo(actor(), **datos)
    pendiente = CorreoPendiente.objects.get()
    assert pendiente.cuidador_id == nuevo.pk
    assert CORREO not in pendiente.correo_cifrado and "rosa" not in pendiente.correo_cifrado
    assert correo_guardado(nuevo) == CORREO


def test_el_temporal_no_tiene_correo(datos):
    registrar_temporal(actor(), **datos)
    assert not CorreoPendiente.objects.exists()
    with pytest.raises(TypeError):
        registrar_temporal(actor(), **{**datos, "correo": CORREO})


@pytest.mark.parametrize("correo", ["", "sin-arroba", "a@b", "x" * 250 + "@ejemplo.com", None])
def test_correo_invalido_no_registra(correo, datos, almacen):
    with pytest.raises(ValidationError) as error:
        fijo(actor(), **{**datos, "correo": correo})
    assert list(error.value.message_dict) == ["correo"]
    assert not almacen.objetos and not Cuidador.objects.exists()


def test_otro_padre_no_cambia_el_correo(datos):
    primero = fijo(actor(), **datos)
    fijo(actor(), **{**datos, "correo": "otra@example.com", "foto": subida()})
    assert CorreoPendiente.objects.count() == 1
    assert correo_guardado(primero) == CORREO


def test_activar_crea_la_cuenta_con_el_correo_y_lo_borra(datos):
    nuevo = fijo(actor(), **datos)
    cuentas = CuentasFalsas()
    activado = activar_fijo(nuevo.pk, cuentas=cuentas)
    assert activado.perfil_id == 77
    assert cuentas.llamadas == [
        {"institucion_id": PLANTEL, "cedula": cedula(1), "nombres": "Rosa", "apellidos": "Mena", "correo": CORREO}
    ]
    assert not CorreoPendiente.objects.exists()
    # Ya tiene cuenta: no se crea otra ni se vuelve a pedir el correo.
    assert activar_fijo(nuevo.pk, cuentas=cuentas).perfil_id == 77
    assert len(cuentas.llamadas) == 1
    fijo(actor(), **{**datos, "foto": subida()})
    assert not CorreoPendiente.objects.exists()


def test_el_temporal_y_el_titular_no_reciben_cuenta(datos):
    temporal = registrar_temporal(actor(), **datos)
    titular = asegurar_titular(**TITULAR)
    cuentas = CuentasFalsas()
    for quien in (temporal, titular):
        with pytest.raises(CuentaNoCreada):
            activar_fijo(quien.pk, cuentas=cuentas)
    assert cuentas.llamadas == []


def test_sin_correo_no_se_activa(datos):
    nuevo = fijo(actor(), **datos)
    CorreoPendiente.objects.all().delete()
    with pytest.raises(CuentaNoCreada):
        activar_fijo(nuevo.pk, cuentas=CuentasFalsas())
    nuevo.refresh_from_db()
    assert nuevo.perfil_id is None


def test_si_falla_la_cuenta_se_conserva_el_correo(datos):
    nuevo = fijo(actor(), **datos)

    class Caidas:
        def crear_cuenta_fijo(self, **datos):
            raise ConnectionError

    with pytest.raises(ConnectionError):
        activar_fijo(nuevo.pk, cuentas=Caidas())
    nuevo.refresh_from_db()
    assert nuevo.perfil_id is None
    assert correo_guardado(nuevo) == CORREO
    assert activar_fijo(nuevo.pk, cuentas=CuentasFalsas()).perfil_id == 77


def test_dos_cuentas_distintas_para_el_mismo_fijo_se_rechazan(datos):
    nuevo = fijo(actor(), **datos)

    class OtraAprobacion(CuentasFalsas):
        def crear_cuenta_fijo(self, **datos):
            # Mientras tanto, otra aprobación guardó un perfil distinto.
            Cuidador.objects.filter(pk=nuevo.pk).update(perfil_id=55)
            return super().crear_cuenta_fijo(**datos)

    with pytest.raises(CuentaNoCreada):
        activar_fijo(nuevo.pk, cuentas=OtraAprobacion())
    nuevo.refresh_from_db()
    assert nuevo.perfil_id == 55


# --- Carrera del titular ---


def test_titular_simultaneo_devuelve_el_existente(monkeypatch):
    existente = asegurar_titular(**TITULAR)
    original = services._titular_existente
    consultas = []

    def no_lo_ve_la_primera_vez(*args):
        consultas.append(args)
        return None if len(consultas) == 1 else original(*args)

    monkeypatch.setattr(services, "_titular_existente", no_lo_ve_la_primera_vez)
    assert asegurar_titular(**TITULAR).pk == existente.pk
    assert Cuidador.objects.filter(es_titular=True).count() == 1


def test_titular_no_oculta_otro_error_de_la_base(monkeypatch):
    def falla(self, *args, **kwargs):
        raise IntegrityError("otro error")

    monkeypatch.setattr(Cuidador, "save", falla)
    with pytest.raises(IntegrityError):
        asegurar_titular(**TITULAR)


class BloqueoMutuo(DatabaseError):
    def __str__(self):
        return "('40001', 'Transaction was deadlocked ... (1205)')"


def test_activar_reintenta_un_bloqueo_mutuo(monkeypatch, datos):
    guardar, llamadas = services._guardar_cuenta, []

    def falla_una_vez(*args):
        llamadas.append(1)
        if len(llamadas) == 1:
            raise BloqueoMutuo
        return guardar(*args)

    monkeypatch.setattr(services, "_guardar_cuenta", falla_una_vez)
    monkeypatch.setattr(services.time, "sleep", lambda segundos: None)
    cuidador = fijo(actor(), **datos)
    assert activar_fijo(cuidador.pk, cuentas=CuentasFalsas()).perfil_id == 77
    assert len(llamadas) == 2


def test_activar_no_reintenta_otros_errores(monkeypatch, datos):
    llamadas = []

    def falla(*args):
        llamadas.append(1)
        raise DatabaseError("otro error")

    monkeypatch.setattr(services, "_guardar_cuenta", falla)
    with pytest.raises(DatabaseError):
        activar_fijo(fijo(actor(), **datos).pk, cuentas=CuentasFalsas())
    assert len(llamadas) == 1
