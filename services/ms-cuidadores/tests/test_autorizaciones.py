from datetime import datetime, timedelta, timezone as tz

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from cuidadores import autorizaciones as a
from cuidadores.firma import firma_valida
from cuidadores.models import AutorizacionCuidador, Cuidador
from cuidadores.services import PermisoDenegado, ReautenticacionRequerida
from tests.conftest import OTRO_PLANTEL, PLANTEL, actor, cedula, subida

pytestmark = pytest.mark.django_db

ESTUDIANTE = 5
PADRE = actor()
ADMIN = actor(rol="ADMIN_ESCOLAR")


class Vinculos:
    def __init__(self, *perfiles):
        self.perfiles = perfiles

    def es_representante(self, *, institucion_id, perfil_id, estudiante_id):
        return institucion_id == PLANTEL and estudiante_id == ESTUDIANTE and perfil_id in self.perfiles


class VinculosCaido:
    def es_representante(self, **datos):
        raise ConnectionError


VINCULOS = Vinculos(10)


def hoy(dias=0):
    return timezone.localdate() + timedelta(days=dias)


@pytest.fixture
def solicitar(almacen):
    def _solicitar(numero=1, quien=PADRE, vinculos=VINCULOS):
        return a.solicitar_fijo(
            quien, estudiante_id=ESTUDIANTE, cedula=cedula(numero), nombres="Rosa", apellidos="Mena",
            foto=subida(), almacen=almacen, vinculos=vinculos,
        )

    return _solicitar


@pytest.fixture
def temporal(almacen):
    def _temporal(numero=1, inicio=0, fin=0, quien=PADRE, vinculos=VINCULOS):
        return a.crear_temporal(
            quien, estudiante_id=ESTUDIANTE, cedula=cedula(numero), nombres="Rosa", apellidos="Mena",
            foto=subida(), almacen=almacen, vinculos=vinculos, fecha_inicio=hoy(inicio), fecha_fin=hoy(fin),
        )

    return _temporal


def aprobar(autorizacion, perfil_id=77):
    return a.aprobar(ADMIN, autorizacion.pk, crear_cuenta=lambda cuidador: perfil_id)


def titular(estudiante_id=ESTUDIANTE):
    return a.autorizar_titular(
        institucion_id=PLANTEL, estudiante_id=estudiante_id, perfil_id=10,
        cedula=cedula(50), nombres="Luis", apellidos="Mena",
    )


def guardada(autorizacion):
    """La fila tal como quedó en la base, con la firma comprobada."""
    fila = AutorizacionCuidador.objects.select_related("cuidador").get(pk=autorizacion.pk)
    assert firma_valida(fila)
    return fila


# --- Solicitud, alta y roles ---


def test_el_fijo_nace_pendiente_y_sin_rango(solicitar):
    fila = guardada(solicitar())
    assert (fila.estado, fila.fecha_inicio, fila.fecha_fin) == ("PENDIENTE", None, None)
    assert (fila.institucion_id, fila.solicitada_por_perfil_id) == (PLANTEL, 10)


def test_el_temporal_nace_aprobado_y_sin_perfil(temporal):
    fila = guardada(temporal(fin=2))
    assert (fila.estado, fila.fecha_inicio, fila.fecha_fin) == ("APROBADA", hoy(), hoy(2))
    assert fila.cuidador.perfil_id is None


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "ADMIN_ESCOLAR", "GUARDIA", "CUIDADOR_FIJO"])
def test_solo_el_padre_solicita_y_crea(rol, solicitar, temporal):
    for alta in (solicitar, temporal):
        with pytest.raises(PermisoDenegado):
            alta(quien=actor(rol=rol))


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "PADRE", "GUARDIA", "CUIDADOR_FIJO"])
def test_solo_el_colegio_aprueba_y_rechaza(rol, solicitar):
    pk = solicitar().pk
    with pytest.raises(PermisoDenegado):
        a.aprobar(actor(rol=rol), pk, crear_cuenta=lambda c: 1)
    with pytest.raises(PermisoDenegado):
        a.rechazar(actor(rol=rol), pk)


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "GUARDIA", "CUIDADOR_FIJO"])
def test_otros_roles_no_revocan(rol, temporal):
    with pytest.raises(PermisoDenegado):
        a.revocar(actor(rol=rol), temporal().pk, vinculos=VINCULOS)


def test_todo_exige_step_up(solicitar, temporal):
    pendiente, vigente = solicitar(1), temporal(2)
    padre, admin = actor(step_up=False), actor(rol="ADMIN_ESCOLAR", step_up=False)
    for operacion in (
        lambda: solicitar(3, quien=padre),
        lambda: temporal(3, quien=padre),
        lambda: a.aprobar(admin, pendiente.pk, crear_cuenta=lambda c: 1),
        lambda: a.rechazar(admin, pendiente.pk),
        lambda: a.revocar(padre, vigente.pk, vinculos=VINCULOS),
        lambda: a.revocar(admin, vigente.pk, vinculos=VINCULOS),
    ):
        with pytest.raises(ReautenticacionRequerida):
            operacion()


def test_el_estudiante_debe_estar_vinculado(solicitar, temporal, almacen):
    for alta in (solicitar, temporal):
        with pytest.raises(PermisoDenegado):
            alta(vinculos=Vinculos())
        with pytest.raises(ConnectionError):
            alta(vinculos=VinculosCaido())
    assert not almacen.objetos and not Cuidador.objects.exists()


def test_no_se_repite_una_solicitud_viva(solicitar):
    primera = solicitar()
    with pytest.raises(a.ConflictoAutorizacion):
        solicitar()
    a.rechazar(ADMIN, primera.pk)
    assert solicitar().cuidador_id == primera.cuidador_id


# --- Rango del temporal ---


@pytest.mark.parametrize(("inicio", "fin"), [(0, 0), (0, 6), (3, 9)])
def test_rango_de_1_a_7_dias(inicio, fin, temporal):
    assert temporal(inicio=inicio, fin=fin).pk


@pytest.mark.parametrize(
    ("inicio", "fin", "campo"), [(0, 7, "fecha_fin"), (1, 0, "fecha_fin"), (-1, 0, "fecha_inicio")]
)
def test_rango_invalido(inicio, fin, campo, temporal, almacen):
    with pytest.raises(ValidationError) as error:
        temporal(inicio=inicio, fin=fin)
    assert list(error.value.message_dict) == [campo]
    assert not almacen.objetos


def test_hoy_es_la_fecha_de_ecuador(temporal, monkeypatch):
    # Las 02:00 UTC del día 16 son las 21:00 del día 15 en Guayaquil.
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 16, 2, tzinfo=tz.utc))
    assert hoy().day == 15
    assert temporal().fecha_inicio.day == 15


# --- Cupo ---


def test_el_cupo_es_de_5_y_no_deja_rastros(temporal, almacen):
    for numero in range(5):
        temporal(numero)
    with pytest.raises(a.ConflictoAutorizacion, match="5 autorizaciones"):
        temporal(9)
    assert len(almacen.objetos) == Cuidador.objects.count() == 5


def test_pendientes_y_titular_no_ocupan_cupo(solicitar, temporal):
    titular()
    for numero in range(6):
        solicitar(numero)
    for numero in range(10, 15):
        temporal(numero)
    assert a.vigentes(PLANTEL, ESTUDIANTE).count() == 6


def test_aprobar_respeta_el_cupo(solicitar, temporal):
    pendiente = solicitar()
    for numero in range(10, 15):
        temporal(numero)
    with pytest.raises(a.ConflictoAutorizacion):
        a.aprobar(ADMIN, pendiente.pk, crear_cuenta=lambda c: pytest.fail("no debe crear la cuenta"))
    assert guardada(pendiente).estado == "PENDIENTE"


def test_revocar_libera_el_cupo(temporal):
    filas = [temporal(numero) for numero in range(5)]
    a.revocar(PADRE, filas[0].pk, vinculos=VINCULOS)
    temporal(9)


def test_vencer_libera_el_cupo_al_dia_siguiente(temporal, monkeypatch):
    for numero in range(5):
        temporal(numero, fin=1)
    ahora = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: ahora + timedelta(days=1))
    with pytest.raises(a.ConflictoAutorizacion):
        temporal(9)
    monkeypatch.setattr(timezone, "now", lambda: ahora + timedelta(days=2))
    temporal(9)


# --- Aprobar, rechazar y revocar ---


def test_aprobar_crea_la_cuenta_una_sola_vez(solicitar, almacen):
    primera = solicitar()
    fila = guardada(aprobar(primera))
    assert (fila.estado, fila.cuidador.perfil_id, fila.acceso_emitido_por_id) == ("APROBADA", 77, 10)
    assert fila.acceso_emitido_en

    class Todos:
        def es_representante(self, **datos):
            return True

    otra = a.solicitar_fijo(
        PADRE, estudiante_id=6, cedula=cedula(1), nombres="Rosa", apellidos="Mena",
        foto=subida(), almacen=almacen, vinculos=Todos(),
    )
    a.aprobar(ADMIN, otra.pk, crear_cuenta=lambda c: pytest.fail("ya tiene cuenta"))


def test_si_falla_la_cuenta_no_se_aprueba(solicitar):
    pendiente = solicitar()

    def fallar(cuidador):
        raise ConnectionError

    with pytest.raises(ConnectionError):
        a.aprobar(ADMIN, pendiente.pk, crear_cuenta=fallar)
    fila = guardada(pendiente)
    assert (fila.estado, fila.cuidador.perfil_id) == ("PENDIENTE", None)


def test_rechazar_guarda_el_motivo(solicitar):
    pendiente = solicitar()
    with pytest.raises(ValidationError):
        a.rechazar(ADMIN, pendiente.pk, motivo="x" * 256)
    a.rechazar(ADMIN, pendiente.pk, motivo=" Documento ilegible ")
    fila = guardada(pendiente)
    assert (fila.estado, fila.motivo_rechazo, fila.rechazada_por_id) == ("RECHAZADA", "Documento ilegible", 10)


def test_una_solicitud_resuelta_no_se_vuelve_a_resolver(solicitar):
    aprobada, rechazada = aprobar(solicitar(1)), a.rechazar(ADMIN, solicitar(2).pk)
    for fila in (aprobada, rechazada):
        with pytest.raises(a.ConflictoAutorizacion):
            aprobar(fila)
        with pytest.raises(a.ConflictoAutorizacion):
            a.rechazar(ADMIN, fila.pk)


@pytest.mark.parametrize("quien", [PADRE, ADMIN])
def test_revocan_el_padre_y_el_colegio(quien, solicitar, temporal):
    for fila in (aprobar(solicitar(1)), temporal(2)):
        a.revocar(quien, fila.pk, vinculos=VinculosCaido())
        fila = guardada(fila)
        assert (fila.estado, fila.revocada_por_id) == ("REVOCADA", 10)
        assert fila.revocada_en


def test_revoca_otro_representante_pero_no_un_padre_ajeno(temporal):
    pk = temporal().pk
    otro = actor()
    otro.perfil_id = "11"
    with pytest.raises(a.AutorizacionNoEncontrada):
        a.revocar(otro, pk, vinculos=VINCULOS)
    assert a.revocar(otro, pk, vinculos=Vinculos(10, 11)).estado == "REVOCADA"


def test_solo_se_revoca_lo_vigente(solicitar, temporal, monkeypatch):
    pendiente, revocada, vencida = solicitar(1), temporal(2), temporal(3)
    a.revocar(PADRE, revocada.pk, vinculos=VINCULOS)
    ahora = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: ahora + timedelta(days=1))
    for fila in (pendiente, revocada, vencida):
        with pytest.raises(a.ConflictoAutorizacion):
            a.revocar(PADRE, fila.pk, vinculos=VINCULOS)


def test_otro_plantel_no_ve_la_autorizacion(solicitar, temporal):
    ajeno = actor(rol="ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    with pytest.raises(a.AutorizacionNoEncontrada):
        a.aprobar(ajeno, solicitar(1).pk, crear_cuenta=lambda c: 1)
    with pytest.raises(a.AutorizacionNoEncontrada):
        a.revocar(ajeno, temporal(2).pk, vinculos=VINCULOS)


# --- Titular ---


def test_titular_aprobado_sin_duplicar_y_un_cuidador_por_padre():
    fila = guardada(titular())
    assert (fila.estado, fila.cuidador.es_titular, fila.cuidador.perfil_id) == ("APROBADA", True, 10)
    assert titular().pk == fila.pk
    assert titular(estudiante_id=6).cuidador_id == fila.cuidador_id


def test_el_titular_no_se_revoca_como_un_delegado():
    with pytest.raises(a.ConflictoAutorizacion, match="vínculo"):
        a.revocar(ADMIN, titular().pk, vinculos=VINCULOS)


# --- Firma ---


@pytest.mark.parametrize(
    "cambio",
    [
        {"estado": "PENDIENTE"},
        {"estudiante_id": 6},
        {"solicitada_por_perfil_id": 99},
        {"fecha_fin": "2030-01-01"},
        {"firma_hmac": ""},
        {"firma_hmac": "0" * 64},
    ],
)
def test_un_cambio_directo_en_la_autorizacion_invalida_la_firma(cambio, temporal):
    fila = temporal()
    AutorizacionCuidador.objects.filter(pk=fila.pk).update(**cambio)
    with pytest.raises(a.FirmaInvalida):
        a.revocar(ADMIN, fila.pk, vinculos=VINCULOS)


@pytest.mark.parametrize("cambio", [{"cedula": cedula(99)}, {"perfil_id": 99}])
def test_un_cambio_directo_en_el_cuidador_invalida_la_firma(cambio, solicitar):
    fila = aprobar(solicitar())
    Cuidador.objects.filter(pk=fila.cuidador_id).update(**cambio)
    with pytest.raises(a.FirmaInvalida):
        a.revocar(ADMIN, fila.pk, vinculos=VINCULOS)


def test_la_firma_depende_de_la_clave(temporal, settings):
    fila = temporal()
    settings.HMAC_AUTORIZACIONES_KEY = b"otra clave de al menos 32 bytes!!"
    assert not firma_valida(fila)


def test_si_falla_el_alta_se_borra_la_foto(temporal, almacen, monkeypatch):
    def fallar(autorizacion):
        raise RuntimeError

    monkeypatch.setattr(a, "firmar", fallar)
    with pytest.raises(RuntimeError):
        temporal()
    assert not almacen.objetos and not Cuidador.objects.exists()
