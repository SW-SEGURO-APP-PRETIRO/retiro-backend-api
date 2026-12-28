"""Suplantación de un fijo, por HTTP: el padre no se entera y el colegio decide."""
import pytest
from django.utils import timezone

from cuidadores import puertos
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from tests.conftest import OTRO_PLANTEL
from tests.test_api import OTRO_PADRE, PERFIL_FIJO, URL, almacen, alta_fijo, cliente, padre, redis_falso  # noqa: F401

pytestmark = pytest.mark.django_db
CONFLICTOS = "/api/v1/cuidadores/conflictos/"
FALSO, REAL = "carlos@example.com", "rosa@example.com"


@pytest.fixture
def cuentas(monkeypatch):
    llamadas = []

    class Cuentas:
        def crear_cuenta_fijo(self, **datos):
            llamadas.append(datos)
            return PERFIL_FIJO

    monkeypatch.setattr(puertos, "cuentas", lambda token: Cuentas())
    return llamadas


@pytest.fixture
def solicitudes(almacen, monkeypatch):  # noqa: F811
    """Carlos registra primero a Rosa con su correo; Ana la registra después con el verdadero."""

    class Todos:
        def es_representante(self, **datos):
            return True

    monkeypatch.setattr(puertos, "vinculos", lambda token: Todos())
    carlos = padre().post(f"{URL}fijos/", alta_fijo(correo=FALSO, nombres="Rosita"), format="multipart")
    ana = padre(OTRO_PADRE).post(f"{URL}fijos/", alta_fijo(correo=REAL, estudiante_id=6), format="multipart")
    assert (carlos.status_code, ana.status_code) == (201, 201), (carlos.json(), ana.json())
    return carlos.json(), ana.json()


def aprobar(solicitud):
    return cliente().post(f"{URL}{solicitud['id']}/aprobar/")


def abierto() -> str:
    [conflicto] = cliente().get(CONFLICTOS).json()["results"]
    return f"{CONFLICTOS}{conflicto['id']}/"


def test_el_padre_recibe_lo_mismo_que_en_un_alta_nueva(solicitudes):
    carlos, ana = solicitudes
    assert ana["cuidador"]["nombres"] == "Rosa"
    assert carlos.keys() == ana.keys()
    for api, texto in ((padre(OTRO_PADRE), "Rosita"), (padre(), REAL)):
        vistas = [api.get(URL).json(), api.get(f"{URL}{(ana if texto == 'Rosita' else carlos)['id']}/").json()]
        assert texto not in str(vistas)
        assert vistas[1]["datos_en_conflicto"] is None and vistas[1]["correo_registrado"] is None


def test_nadie_se_aprueba_hasta_que_el_colegio_resuelve(solicitudes, cuentas):
    carlos, ana = solicitudes
    for solicitud in solicitudes:
        respuesta = aprobar(solicitud)
        assert respuesta.status_code == 409 and "conflicto" in respuesta.json()["detalle"]
        assert cliente().get(f"{URL}{solicitud['id']}/").json()["datos_en_conflicto"] is True
    assert cuentas == []
    assert set(AutorizacionCuidador.objects.values_list("estado", flat=True)) == {"PENDIENTE"}

    detalle = cliente().get(abierto()).json()
    assert (detalle["correo_registrado"], detalle["correo_propuesto"]) == (FALSO, REAL)
    assert (detalle["cuidador"]["nombres"], detalle["nombres"], detalle["tiene_cuenta"]) == ("Rosita", "Rosa", False)

    respuesta = cliente().post(f"{abierto()}resolver/", {"aceptar": True}, format="json")
    assert respuesta.status_code == 200 and respuesta.json()["estado"] == "VALIDA"
    assert aprobar(carlos).status_code == 409
    assert cliente().get(f"{URL}{ana['id']}/").json()["correo_registrado"] == REAL
    assert aprobar(ana).status_code == 200
    assert [datos["correo"] for datos in cuentas] == [REAL]
    assert cliente().get(CONFLICTOS).json()["results"] == []


def test_con_la_cuenta_creada_no_se_aprueba_a_quien_difiere(solicitudes, cuentas):
    carlos, ana = solicitudes
    cliente().post(f"{abierto()}resolver/", {"aceptar": True}, format="json")
    aprobar(ana)
    # Carlos insiste para otro estudiante.
    otra = padre().post(f"{URL}fijos/", alta_fijo(correo=FALSO, estudiante_id=7), format="multipart")
    assert otra.status_code == 201
    assert aprobar(otra.json()).status_code == 409
    ruta = abierto()
    assert cliente().get(ruta).json()["tiene_cuenta"] is True
    assert cliente().post(f"{ruta}resolver/", {"aceptar": True}, format="json").status_code == 409
    assert cliente().post(f"{ruta}resolver/", {"aceptar": False}, format="json").status_code == 200
    assert Cuidador.objects.get().perfil_id == PERFIL_FIJO and len(cuentas) == 1


def test_reintentar_una_aprobada_sin_cuenta_tambien_exige_resolver(solicitudes, cuentas):
    carlos, _ = solicitudes
    fila = AutorizacionCuidador.objects.select_related("cuidador").get(pk=carlos["id"])
    from cuidadores.autorizaciones import _cambiar_estado

    fila.acceso_emitido_en = timezone.now()
    _cambiar_estado(fila, "APROBADA")
    assert aprobar(carlos).status_code == 409
    assert cuentas == []


def test_solo_el_colegio_del_plantel_ve_y_resuelve(solicitudes):
    ruta = abierto()
    cuerpo = {"aceptar": True}
    for api in (padre(), cliente(rol="ADMIN_SISTEMA", institucion_id=None), cliente(rol="GUARDIA")):
        assert api.get(CONFLICTOS).status_code == 403
        assert api.get(ruta).status_code == 403
        assert api.post(f"{ruta}resolver/", cuerpo, format="json").status_code == 403
    ajeno = cliente(institucion_id=OTRO_PLANTEL)
    assert ajeno.get(CONFLICTOS).json()["results"] == []
    assert ajeno.get(ruta).status_code == 404
    assert ajeno.post(f"{ruta}resolver/", cuerpo, format="json").status_code == 404
    assert cliente(step_up=False).get(ruta).status_code == 200
    assert cliente(step_up=False).post(f"{ruta}resolver/", cuerpo, format="json").status_code == 403
    assert cliente().post(f"{ruta}resolver/", {}, format="json").status_code == 400
    assert PropuestaFijo.objects.filter(estado="CONFLICTO").count() == 1


def test_el_listado_no_muestra_correos(solicitudes):
    texto = str(cliente().get(CONFLICTOS).json())
    assert FALSO not in texto and REAL not in texto
