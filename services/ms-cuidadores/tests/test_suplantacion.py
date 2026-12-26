"""Un padre no puede quedarse con la cuenta de un cuidador ajeno registrándolo primero."""
import pytest

from cuidadores import services
from cuidadores.models import Cuidador, PropuestaFijo
from cuidadores.services import (
    ConflictoDatos,
    CuentaNoCreada,
    activar_fijo,
    exigir_sin_conflicto,
    registrar_fijo,
    resolver_conflicto,
)
from tests.conftest import OTRO_PLANTEL, actor, subida
from tests.test_registro import CuentasFalsas

pytestmark = pytest.mark.django_db
ATACANTE, LEGITIMO, TERCERO = 10, 20, 30
FALSO, REAL = "atacante@example.com", "rosa@example.com"


@pytest.fixture
def eventos(monkeypatch):
    lista = []
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: lista.append(evento))
    return lista


@pytest.fixture
def registrar(datos):
    def _registrar(perfil_id, correo, **extra):
        return registrar_fijo(
            actor(perfil_id=perfil_id), **{**datos, "correo": correo, "foto": subida(), **extra}
        )

    return _registrar


def admin(**extra):
    return actor(rol="ADMIN_ESCOLAR", perfil_id=99, **extra)


def abierta():
    return PropuestaFijo.objects.get(estado="CONFLICTO")


def bloqueado(quien, perfil_id) -> bool:
    quien.refresh_from_db()
    try:
        exigir_sin_conflicto(quien, perfil_id)
    except ConflictoDatos:
        return True
    return False


def test_correo_distinto_bloquea_la_cuenta_sin_avisar_al_padre(
    registrar, almacen, eventos, django_capture_on_commit_callbacks
):
    primero = registrar(ATACANTE, FALSO)
    with django_capture_on_commit_callbacks(execute=True):
        segundo = registrar(LEGITIMO, REAL)
    assert segundo.pk == primero.pk
    assert PropuestaFijo.objects.count() == 2 and len(almacen.objetos) == 2
    # El dato falso puede ser el primero: nadie avanza hasta que el colegio decida.
    assert bloqueado(primero, ATACANTE) and bloqueado(primero, LEGITIMO)
    cuentas = CuentasFalsas()
    with pytest.raises(ConflictoDatos):
        activar_fijo(primero.pk, cuentas=cuentas)
    assert cuentas.llamadas == []
    [evento] = eventos
    assert (evento["tipo"], evento["categoria"]) == ("cuidador.conflicto_datos", "OPERATIVA")
    assert evento["detalle"] == {"cuidador_id": primero.pk, "propuesta_id": abierta().pk}


def test_aceptar_entrega_la_cuenta_al_correo_verdadero(
    registrar, almacen, eventos, django_capture_on_commit_callbacks
):
    quien = registrar(ATACANTE, FALSO, nombres="Falsa")
    registrar(LEGITIMO, REAL)
    registrar(TERCERO, REAL)
    propuesta = PropuestaFijo.objects.get(solicitada_por_perfil_id=LEGITIMO)
    with django_capture_on_commit_callbacks(execute=True):
        resolver_conflicto(admin(), propuesta.pk, aceptar=True, almacen=almacen)
    quien.refresh_from_db()
    assert quien.nombres == "Rosa"
    assert list(almacen.objetos) == [quien.foto_documento_key]
    assert bloqueado(quien, ATACANTE)
    assert not bloqueado(quien, LEGITIMO) and not bloqueado(quien, TERCERO)
    descartada = PropuestaFijo.objects.get(solicitada_por_perfil_id=ATACANTE)
    assert (descartada.estado, descartada.correo_cifrado, descartada.resuelta_por_id) == ("DESCARTADA", "", 99)
    cuentas = CuentasFalsas()
    activar_fijo(quien.pk, cuentas=cuentas)
    assert [llamada["correo"] for llamada in cuentas.llamadas] == [REAL]
    assert eventos[-1]["detalle"]["aceptada"] is True


def test_descartar_conserva_los_datos_anteriores(registrar, almacen, eventos, django_capture_on_commit_callbacks):
    quien = registrar(LEGITIMO, REAL)
    registrar(ATACANTE, FALSO)
    with django_capture_on_commit_callbacks(execute=True):
        resolver_conflicto(admin(), abierta().pk, aceptar=False, almacen=almacen)
    assert list(almacen.objetos) == [quien.foto_documento_key]
    assert bloqueado(quien, ATACANTE) and not bloqueado(quien, LEGITIMO)
    # Quien se equivocó puede registrarlo de nuevo con los datos correctos.
    registrar(ATACANTE, REAL)
    assert not bloqueado(quien, ATACANTE)


@pytest.mark.parametrize("correo, extra", [(REAL, {"nombres": "Otra"}), (FALSO, {})])
def test_con_cuenta_solo_se_bloquea_a_quien_difiere(correo, extra, registrar, almacen):
    quien = registrar(LEGITIMO, REAL)
    activar_fijo(quien.pk, cuentas=CuentasFalsas())
    registrar(ATACANTE, correo, **extra)
    assert bloqueado(quien, ATACANTE) and not bloqueado(quien, LEGITIMO)
    # Aceptar cambiaría el dueño de una cuenta viva: antes hay que corregirla en ms-auth.
    with pytest.raises(ConflictoDatos):
        resolver_conflicto(admin(), abierta().pk, aceptar=True, almacen=almacen)
    quien.refresh_from_db()
    assert (quien.nombres, quien.perfil_id) == ("Rosa", 77)


def test_con_cuenta_los_mismos_datos_no_guardan_otra_vez_el_correo(registrar):
    quien = registrar(LEGITIMO, REAL)
    activar_fijo(quien.pk, cuentas=CuentasFalsas())
    registrar(TERCERO, REAL)
    assert not bloqueado(quien, TERCERO)
    assert not PropuestaFijo.objects.exclude(correo_cifrado="").exists()


def test_mayusculas_tildes_y_espacios_no_son_conflicto(registrar, almacen):
    quien = registrar(LEGITIMO, REAL, nombres="José  Luis")
    registrar(TERCERO, " ROSA@Example.com ", nombres="jose luis", apellidos=" MENA ")
    assert not bloqueado(quien, TERCERO)
    assert len(almacen.objetos) == 1


def test_un_padre_solo_reemplaza_su_propio_conflicto(registrar, almacen, django_capture_on_commit_callbacks):
    quien = registrar(LEGITIMO, REAL)
    registrar(TERCERO, "tercero@example.com")
    with django_capture_on_commit_callbacks(execute=True):
        registrar(ATACANTE, FALSO)
        registrar(ATACANTE, "otro@example.com")
    abiertas = PropuestaFijo.objects.filter(estado="CONFLICTO")
    assert sorted(abiertas.values_list("solicitada_por_perfil_id", flat=True)) == [ATACANTE, TERCERO]
    assert len(almacen.objetos) == 3
    assert bloqueado(quien, LEGITIMO)


def test_registros_simultaneos_con_correos_distintos_quedan_en_conflicto(registrar, almacen, monkeypatch):
    original = services._guardar_con_foto

    def adelantarse(fila, cifrada, destino):
        monkeypatch.setattr(services, "_guardar_con_foto", original)
        registrar(ATACANTE, FALSO)
        original(fila, cifrada, destino)

    monkeypatch.setattr(services, "_guardar_con_foto", adelantarse)
    quien = registrar(LEGITIMO, REAL)
    assert Cuidador.objects.count() == 1 and PropuestaFijo.objects.count() == 2
    assert len(almacen.objetos) == 2
    assert bloqueado(quien, LEGITIMO) and bloqueado(quien, ATACANTE)


def test_si_el_colegio_cambia_los_datos_mientras_se_crea_la_cuenta_no_se_guarda(registrar, almacen):
    quien = registrar(ATACANTE, FALSO)

    class Lenta(CuentasFalsas):
        def crear_cuenta_fijo(self, **datos):
            registrar(LEGITIMO, REAL)
            resolver_conflicto(admin(), abierta().pk, aceptar=True, almacen=almacen)
            return super().crear_cuenta_fijo(**datos)

    with pytest.raises(CuentaNoCreada):
        activar_fijo(quien.pk, cuentas=Lenta())
    quien.refresh_from_db()
    assert quien.perfil_id is None


@pytest.mark.parametrize(
    "quien, error",
    [
        (actor(), services.PermisoDenegado),
        (admin(step_up=False), services.ReautenticacionRequerida),
        (admin(institucion_id=OTRO_PLANTEL), services.PropuestaNoEncontrada),
    ],
)
def test_solo_resuelve_el_administrador_del_plantel_con_step_up(quien, error, registrar, almacen):
    registrar(ATACANTE, FALSO)
    registrar(LEGITIMO, REAL)
    with pytest.raises(error):
        resolver_conflicto(quien, abierta().pk, aceptar=True, almacen=almacen)
    assert abierta()


def test_un_conflicto_se_resuelve_una_sola_vez(registrar, almacen):
    registrar(ATACANTE, FALSO)
    registrar(LEGITIMO, REAL)
    pk = abierta().pk
    resolver_conflicto(admin(), pk, aceptar=False, almacen=almacen)
    with pytest.raises(services.PropuestaNoEncontrada):
        resolver_conflicto(admin(), pk, aceptar=True, almacen=almacen)
