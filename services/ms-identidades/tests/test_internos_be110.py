"""Rutas internas de BE-1.10: buscar membresías y sustituir a un administrador escolar."""
import json
import threading
import time

import pytest
from django.conf import settings
from django.db import connection, transaction
from rest_framework.test import APIClient

from identidades import almacen, cuentas_auth, internos
from identidades.models import AvisoPendiente, MembresiaInstitucion
from tests.conftest import (
    CUENTA,
    OTRO_PLANTEL,
    PLANTEL,
    AlmacenEspia,
    CuentasDoble,
    cedula,
    crear_membresia,
    crear_perfil,
)
from tests.test_altas import alta_de_guardia, alta_de_padre
from tests.test_api import cliente as cliente_jwt
from tests.test_api import redis_falso

pytestmark = pytest.mark.django_db
__all__ = ["redis_falso"]  # autouse: basta con importarla

MEMBRESIAS = "/api/v1/identidades/internos/membresias/"
SUSTITUIR = "/api/v1/identidades/internos/administradores/sustituir/"
PERFILES = "/api/v1/identidades/internos/perfiles/"
PEDIDO = {"institucion_id": PLANTEL, "anterior_usuario_id": 10, "nuevo_usuario_id": 20, "actor_id": 900}
JORNADA = {"puerta_id": 1, "hora_inicio": "07:00", "hora_fin": "14:00", "dias_semana": "1"}


def cliente_interno():
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=settings.INTERNAL_SERVICE_TOKEN)
    return api


@pytest.fixture
def interno():
    return cliente_interno()


def cuentas(respuesta):
    assert respuesta.status_code == 200, respuesta.content
    return [fila["usuario_id"] for fila in respuesta.json()["results"]]


def sustituir(api, **cambios):
    return api.post(SUSTITUIR, {**PEDIDO, **cambios}, format="json")


def crear_nuevo(usuario_id=20):
    """Cuenta que ya tuvo un rol de plantel: perfil y una membresía inactiva."""
    perfil = crear_perfil(usuario_id)
    crear_membresia(usuario_id, "CUIDADOR_FIJO", OTRO_PLANTEL, estado="INACTIVA")
    return perfil


def filas():
    campos = ("usuario_id", "institucion_id", "rol", "estado")
    return list(MembresiaInstitucion.objects.order_by("pk").values_list(*campos))


def estado(usuario_id, institucion_id=PLANTEL):
    return MembresiaInstitucion.objects.get(
        usuario_id=usuario_id, institucion_id=institucion_id, rol="ADMIN_ESCOLAR"
    ).estado


@pytest.fixture
def poblado(db):
    crear_membresia(1, "ADMIN_ESCOLAR")
    crear_membresia(2, "PADRE")
    crear_membresia(3, "PADRE", estado="INACTIVA")
    crear_membresia(4, "ADMIN_ESCOLAR", OTRO_PLANTEL)
    crear_membresia(5, "GUARDIA", OTRO_PLANTEL, **JORNADA)


# --- Quién entra ---


@pytest.mark.parametrize("token", [None, "", "otro-token", "ñ"])
def test_sin_el_token_del_servicio_no_entra_nadie(admin, token):
    crear_perfil(20)
    api = APIClient()
    if token is not None:
        api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token)
    assert [api.get(MEMBRESIAS).status_code, sustituir(api).status_code] == [401, 401]
    assert filas() == [(10, PLANTEL, "ADMIN_ESCOLAR", "ACTIVA")]
    assert not AvisoPendiente.objects.exists()


@pytest.mark.parametrize("claims", [{}, {"rol": "ADMIN_SISTEMA", "institucion_id": None}])
def test_el_jwt_de_una_persona_no_abre_estas_rutas(admin, claims):
    crear_perfil(20)
    api = cliente_jwt(**claims)
    assert [api.get(MEMBRESIAS).status_code, sustituir(api).status_code] == [401, 401]
    assert filas() == [(10, PLANTEL, "ADMIN_ESCOLAR", "ACTIVA")]


# --- Buscar ---


@pytest.mark.parametrize(
    ("consulta", "esperadas"),
    [
        ({}, [1, 2, 3, 4, 5]),
        ({"rol": "PADRE"}, [2, 3]),
        ({"institucion_id": OTRO_PLANTEL}, [4, 5]),
        ({"estado": "INACTIVA"}, [3]),
        ({"estado": "ACTIVA"}, [1, 2, 4, 5]),
        ({"usuario_id": "4,1"}, [1, 4]),
        ({"rol": "ADMIN_ESCOLAR", "institucion_id": PLANTEL}, [1]),
        ({"rol": "PADRE", "estado": "ACTIVA"}, [2]),
        ({"institucion_id": PLANTEL, "usuario_id": "3,4,5"}, [3]),
        ({"rol": "PADRE", "estado": "INACTIVA", "institucion_id": PLANTEL, "usuario_id": "2,3"}, [3]),
        ({"rol": "CUIDADOR_FIJO"}, []),
        ({"usuario_id": "999"}, []),
        ({"usuario_id": " 2 , 3,2,3 "}, [2, 3]),
    ],
)
def test_cada_filtro_y_sus_combinaciones(interno, poblado, consulta, esperadas):
    assert cuentas(interno.get(MEMBRESIAS, consulta)) == esperadas


def test_la_respuesta_no_trae_datos_personales(interno):
    crear_perfil(12)
    crear_membresia(12, "PADRE")
    respuesta = interno.get(MEMBRESIAS)
    assert respuesta.json()["results"] == [
        {"usuario_id": 12, "rol": "PADRE", "institucion_id": PLANTEL, "estado": "ACTIVA"}
    ]
    for dato in (cedula(12), "Ana", "Pérez"):
        assert dato not in respuesta.content.decode()


def test_admite_cien_ids(interno, poblado):
    assert cuentas(interno.get(MEMBRESIAS, {"usuario_id": ",".join(map(str, range(1, 101)))})) == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    "valor",
    [
        ",".join(map(str, range(1, 102))), ",".join(["1"] * 101), "abc", "0", "-1", "+1", "1.5", "²", "١",
        "", "   ", ",", "1,", "1,,2", "1,abc", str(2**63), "9" * 5000,
    ],
    ids=lambda valor: ascii(valor[:12]),
)
def test_lista_de_ids_invalida_es_400(interno, poblado, valor):
    respuesta = interno.get(MEMBRESIAS, {"usuario_id": valor})
    assert respuesta.status_code == 400, respuesta.content[:200]
    assert set(respuesta.json()) == {"usuario_id"}


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("rol", "ADMIN_SISTEMA"), ("rol", "padre"), ("estado", "BORRADA"),
        ("institucion_id", "0"), ("institucion_id", "x"), ("institucion_id", str(2**63)),
    ],
)
def test_filtros_invalidos_son_400(interno, poblado, campo, valor):
    respuesta = interno.get(MEMBRESIAS, {campo: valor})
    assert respuesta.status_code == 400 and set(respuesta.json()) == {campo}


@pytest.mark.parametrize("valor", ["", "   "], ids=["vacio", "espacios"])
@pytest.mark.parametrize("campo", ["rol", "estado", "institucion_id", "usuario_id", "page", "page_size"])
def test_un_parametro_vacio_es_400(interno, poblado, campo, valor):
    respuesta = interno.get(MEMBRESIAS, {campo: valor})
    assert respuesta.status_code == 400, respuesta.content
    assert respuesta.json() == {campo: ["No puede estar vacío."]}


def test_varios_vacios_se_informan_juntos_aunque_haya_filtros_validos(interno, poblado):
    respuesta = interno.get(f"{MEMBRESIAS}?rol=&estado=&institucion_id={PLANTEL}")
    assert respuesta.status_code == 400 and set(respuesta.json()) == {"rol", "estado"}


def test_paginacion_ordenada_y_con_maximo(interno, settings):
    settings.PAGINACION_TAMANO, settings.PAGINACION_MAXIMO = 2, 3
    for usuario in (7, 6, 5, 4, 3):
        crear_membresia(usuario, "PADRE")
    primera = interno.get(MEMBRESIAS)
    assert (primera.json()["count"], cuentas(primera)) == (5, [7, 6])
    assert cuentas(interno.get(MEMBRESIAS, {"page": 3})) == [3]
    assert cuentas(interno.get(MEMBRESIAS, {"page_size": 50})) == [7, 6, 5]
    assert interno.get(MEMBRESIAS, {"page": 4}).status_code == 404


# --- Sustituir ---


@pytest.fixture
def eventos(monkeypatch):
    publicados = []
    monkeypatch.setattr(internos, "publicar_evento_auditoria", lambda **evento: publicados.append(evento))
    return publicados


@pytest.mark.parametrize("previa", [None, "INACTIVA", "ACTIVA"], ids=["sin_admin", "inactiva", "ya_activa"])
def test_sustituye_creando_reactivando_o_solo_dando_de_baja(interno, admin, previa):
    perfil = crear_nuevo() if previa != "ACTIVA" else crear_perfil(20)
    anterior = MembresiaInstitucion.objects.get(usuario_id=10)
    antes = crear_membresia(20, "ADMIN_ESCOLAR", estado=previa) if previa else None
    respuesta = sustituir(interno)
    assert respuesta.status_code == 200, respuesta.json()
    base = {"rol": "ADMIN_ESCOLAR", "institucion_id": PLANTEL}
    assert respuesta.json() == {
        "nueva": {"usuario_id": 20, **base, "estado": "ACTIVA"},
        "anterior": {"usuario_id": 10, **base, "estado": "INACTIVA"},
    }
    assert (estado(10), estado(20)) == ("INACTIVA", "ACTIVA")
    nueva = MembresiaInstitucion.objects.get(usuario_id=20, rol="ADMIN_ESCOLAR")
    if antes:
        assert nueva.pk == antes.pk
    assert perfil.cedula not in respuesta.content.decode()
    avisos = [json.loads(a.cuerpo) for a in AvisoPendiente.objects.order_by("pk")]
    assert sorted(a.cola for a in AvisoPendiente.objects.all()) == ["auth.revocaciones", "retiros.revocaciones"]
    for aviso in avisos:
        assert (aviso["tipo"], aviso["actor_id"], aviso["usuario_id"]) == ("membresia.desactivada", 900, 10)
        assert (aviso["membresia_id"], aviso["institucion_id"]) == (anterior.pk, PLANTEL)


def test_publica_la_sustitucion_solo_al_confirmar(interno, admin, eventos, django_capture_on_commit_callbacks,
                                                  monkeypatch):
    from identidades import avisos, services

    monkeypatch.setattr(avisos, "enviar", lambda ids: 0)
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: None)
    crear_nuevo()
    with django_capture_on_commit_callbacks() as pendientes:
        assert sustituir(interno, ip_origen="10.0.0.7").status_code == 200
    assert eventos == []
    for confirmar in pendientes:
        confirmar()
    anterior, nueva = (MembresiaInstitucion.objects.get(usuario_id=u, rol="ADMIN_ESCOLAR") for u in (10, 20))
    assert eventos == [
        {
            "categoria": "OPERATIVA", "tipo": "administrador.sustituido", "institucion_id": PLANTEL,
            "actor_id": 900, "ip_origen": "10.0.0.7",
            "detalle": {
                "anterior_usuario_id": 10, "nuevo_usuario_id": 20,
                "membresia_anterior_id": anterior.pk, "membresia_nueva_id": nueva.pk,
            },
        }
    ]


def test_tras_el_alta_real_por_perfiles_solo_da_de_baja_al_anterior(interno, admin, eventos,
                                                                  django_capture_on_commit_callbacks, monkeypatch):
    from identidades import avisos, services

    monkeypatch.setattr(avisos, "enviar", lambda ids: 0)
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: None)
    alta = {
        "usuario_id": 20, "institucion_id": PLANTEL, "rol": "ADMIN_ESCOLAR", "cedula": cedula(20),
        "nombres": "Rosa", "apellidos": "Mena", "telefono": "",
    }
    assert interno.post(PERFILES, alta, format="json").status_code == 201
    creada = MembresiaInstitucion.objects.values().get(usuario_id=20)
    with django_capture_on_commit_callbacks(execute=True):
        assert sustituir(interno).status_code == 200
    assert MembresiaInstitucion.objects.values().get(usuario_id=20) == creada
    assert (estado(10), estado(20)) == ("INACTIVA", "ACTIVA")
    assert AvisoPendiente.objects.count() == 2
    [evento] = eventos
    assert (evento["tipo"], evento["detalle"]["membresia_nueva_id"]) == ("administrador.sustituido", creada["id"])


def test_un_admin_sistema_no_recibe_un_plantel(interno, admin, eventos, django_capture_on_commit_callbacks):
    alta = {
        "usuario_id": 20, "institucion_id": None, "rol": "ADMIN_SISTEMA", "cedula": cedula(20),
        "nombres": "Rosa", "apellidos": "Mena", "telefono": "",
    }
    assert interno.post(PERFILES, alta, format="json").status_code == 201
    antes = filas()
    with django_capture_on_commit_callbacks(execute=True) as pendientes:
        respuesta = sustituir(interno)
    assert respuesta.status_code == 409
    assert respuesta.json() == {"detalle": "La cuenta nueva no tiene un rol de plantel."}
    assert (filas(), pendientes, eventos) == (antes, [], [])
    assert not AvisoPendiente.objects.exists()


def test_con_un_padre_inactivo_en_el_plantel_se_crea_la_membresia_de_admin(interno, admin):
    crear_perfil(20)
    padre = crear_membresia(20, "PADRE", estado="INACTIVA")
    assert sustituir(interno).status_code == 200
    padre.refresh_from_db()
    assert padre.estado == "INACTIVA"
    assert MembresiaInstitucion.objects.filter(usuario_id=20).count() == 2
    assert estado(20) == "ACTIVA"


def test_si_la_transaccion_se_revierte_no_queda_ni_se_publica_nada(admin, eventos,
                                                                  django_capture_on_commit_callbacks):
    crear_nuevo()
    antes = filas()
    with django_capture_on_commit_callbacks(execute=True) as pendientes:
        with pytest.raises(RuntimeError), transaction.atomic():
            internos.sustituir_administrador(**PEDIDO)
            raise RuntimeError("revertir")
    assert (pendientes, eventos, filas()) == ([], [], antes)
    assert not AvisoPendiente.objects.exists()


def test_si_falla_la_baja_no_queda_activo_el_nuevo(admin, monkeypatch):
    crear_nuevo()
    antes = filas()

    def fallar(*args, **kwargs):
        raise RuntimeError("sin base")

    monkeypatch.setattr(internos, "dar_de_baja", fallar)
    with pytest.raises(RuntimeError):
        internos.sustituir_administrador(**PEDIDO)
    assert filas() == antes


def _misma_cuenta():
    return {"nuevo_usuario_id": 10}


def _anterior_no_es_admin():
    crear_membresia(30, "PADRE")
    return {"anterior_usuario_id": 30}


def _anterior_inactivo():
    crear_membresia(30, "ADMIN_ESCOLAR", estado="INACTIVA")
    return {"anterior_usuario_id": 30}


def _anterior_de_otro_plantel():
    crear_membresia(30, "ADMIN_ESCOLAR", OTRO_PLANTEL)
    return {"anterior_usuario_id": 30}


def _nuevo_es_padre_en_otro_plantel():
    crear_membresia(20, "PADRE", OTRO_PLANTEL)
    return {}


def _nuevo_es_admin_de_otro_plantel():
    crear_membresia(20, "ADMIN_ESCOLAR", OTRO_PLANTEL)
    return {}


def _nuevo_es_padre_aqui_y_fue_admin():
    crear_membresia(20, "ADMIN_ESCOLAR", estado="INACTIVA")
    crear_membresia(20, "PADRE")
    return {}


@pytest.mark.parametrize(
    "preparar",
    [
        _misma_cuenta, _anterior_no_es_admin, _anterior_inactivo, _anterior_de_otro_plantel,
        _nuevo_es_padre_en_otro_plantel, _nuevo_es_admin_de_otro_plantel, _nuevo_es_padre_aqui_y_fue_admin,
    ],
)
def test_los_conflictos_dan_409_y_no_cambian_nada(interno, admin, preparar):
    crear_nuevo()
    cambios = preparar()
    antes = filas()
    respuesta = sustituir(interno, **cambios)
    assert respuesta.status_code == 409, respuesta.json()
    assert set(respuesta.json()) == {"detalle"}
    assert filas() == antes
    assert not AvisoPendiente.objects.exists()


def test_un_nuevo_sin_perfil_es_404(interno, admin):
    antes = filas()
    assert sustituir(interno).status_code == 404
    assert filas() == antes
    assert not AvisoPendiente.objects.exists()


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        *[(campo, valor) for campo in PEDIDO for valor in (None, 0, -1, "x", True, 2**63)],
        ("ip_origen", "no-es-ip"),
    ],
)
def test_datos_invalidos_dan_400(interno, admin, campo, valor):
    crear_nuevo()
    antes = filas()
    respuesta = sustituir(interno, **{campo: valor})
    assert respuesta.status_code == 400, respuesta.json()
    assert set(respuesta.json()) == {campo}
    assert filas() == antes


@pytest.mark.parametrize("campo", list(PEDIDO))
def test_los_campos_son_obligatorios(interno, campo):
    cuerpo = {clave: valor for clave, valor in PEDIDO.items() if clave != campo}
    respuesta = interno.post(SUSTITUIR, cuerpo, format="json")
    assert respuesta.status_code == 400 and set(respuesta.json()) == {campo}


# --- Concurrencia ---


@pytest.mark.skipif(connection.vendor != "microsoft", reason="SQLite no bloquea filas")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("nuevos", [(20, 21), (20, 20)], ids=["cuentas_distintas", "misma_cuenta"])
def test_dos_sustituciones_simultaneas_del_mismo_anterior(monkeypatch, nuevos):
    from identidades import avisos, services

    monkeypatch.setattr(avisos, "enviar", lambda ids: 0)
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: None)
    monkeypatch.setattr(internos, "publicar_evento_auditoria", lambda **evento: None)
    baja = internos.dar_de_baja

    def baja_lenta(*args, **kwargs):
        time.sleep(1)  # la otra petición llega mientras esta todavía tiene los bloqueos
        baja(*args, **kwargs)

    monkeypatch.setattr(internos, "dar_de_baja", baja_lenta)
    crear_membresia(10, "ADMIN_ESCOLAR")
    for usuario in set(nuevos):
        crear_nuevo(usuario)
    salida, estados = threading.Barrier(2), []

    def pedir(nuevo):
        try:
            salida.wait(timeout=10)
            estados.append(sustituir(cliente_interno(), nuevo_usuario_id=nuevo).status_code)
        finally:
            connection.close()

    hilos = [threading.Thread(target=pedir, args=(nuevo,)) for nuevo in nuevos]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=60)

    assert sorted(estados) == [200, 409]
    assert MembresiaInstitucion.objects.filter(institucion_id=PLANTEL, estado="ACTIVA").count() == 1
    assert estado(10) == "INACTIVA"
    assert AvisoPendiente.objects.count() == 2


@pytest.mark.skipif(connection.vendor != "microsoft", reason="SQLite no bloquea filas")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ambos_admin", [True, False], ids=["los_dos_admin", "solo_a"])
@pytest.mark.parametrize("vuelta", range(3))
def test_sustituciones_cruzadas_nunca_dejan_el_plantel_sin_administrador(monkeypatch, ambos_admin, vuelta):
    from identidades import avisos, services

    monkeypatch.setattr(avisos, "enviar", lambda ids: 0)
    monkeypatch.setattr(services, "publicar_evento_auditoria", lambda **evento: None)
    monkeypatch.setattr(internos, "publicar_evento_auditoria", lambda **evento: None)
    baja = internos.dar_de_baja

    def baja_lenta(*args, **kwargs):
        time.sleep(1)
        baja(*args, **kwargs)

    monkeypatch.setattr(internos, "dar_de_baja", baja_lenta)
    for usuario in (10, 20):
        crear_perfil(usuario)
    crear_membresia(10, "ADMIN_ESCOLAR")
    crear_membresia(20, "ADMIN_ESCOLAR", estado="ACTIVA" if ambos_admin else "INACTIVA")
    salida, estados = threading.Barrier(2), []

    def pedir(anterior, nuevo):
        try:
            salida.wait(timeout=10)
            respuesta = sustituir(cliente_interno(), anterior_usuario_id=anterior, nuevo_usuario_id=nuevo)
            estados.append(respuesta.status_code)
        finally:
            connection.close()

    hilos = [threading.Thread(target=pedir, args=par) for par in ((10, 20), (20, 10))]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=60)

    activos = MembresiaInstitucion.objects.filter(institucion_id=PLANTEL, estado="ACTIVA").count()
    assert activos == 1, (estados, filas())
    # En serie: con los dos activos, la segunda deshace la primera. Si B no lo era, su pedido puede
    # llegar antes (409) o después (200) de que A lo active.
    assert len(estados) == 2 and set(estados) <= {200, 409}, estados
    assert AvisoPendiente.objects.count() == 2 * estados.count(200)
    if ambos_admin:
        assert estados == [200, 200]
    else:
        assert 200 in estados


# --- Con las altas de padre y guardia (#94) ---


@pytest.fixture
def altas_reales():
    cuentas, fotos = CuentasDoble(), AlmacenEspia()
    cuentas_auth.usar(cuentas)
    almacen.usar(fotos)
    yield
    cuentas_auth.usar(None)
    almacen.usar(None)


@pytest.mark.parametrize("dar_de_alta", [alta_de_padre, alta_de_guardia], ids=["padre", "guardia"])
def test_un_padre_o_guardia_de_alta_solo_sustituye_tras_su_baja(interno, admin, altas_reales, dar_de_alta):
    assert dar_de_alta().status_code == 201
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    antes = filas()

    respuesta = sustituir(interno, nuevo_usuario_id=CUENTA)
    assert respuesta.status_code == 409
    assert "rol activo" in respuesta.json()["detalle"]
    assert filas() == antes
    assert not AvisoPendiente.objects.exists()

    baja = cliente_jwt().post(f"/api/v1/identidades/membresias/{membresia.pk}/desactivar/")
    assert baja.status_code == 200, baja.json()
    assert sustituir(interno, nuevo_usuario_id=CUENTA).status_code == 200
    assert (estado(10), estado(CUENTA)) == ("INACTIVA", "ACTIVA")
    membresia.refresh_from_db()
    assert membresia.estado == "INACTIVA"
    avisados = [json.loads(aviso.cuerpo)["usuario_id"] for aviso in AvisoPendiente.objects.order_by("pk")]
    assert avisados == [CUENTA, CUENTA, 10, 10]
