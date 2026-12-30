from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from cuidadores import autorizaciones as a
from cuidadores import bloqueos as b
from cuidadores.models import AutorizacionCuidador, Cuidador, PersonaBloqueada
from cuidadores.services import PermisoDenegado, ReautenticacionRequerida
from tests.conftest import ESTUDIANTE, OTRO_PLANTEL, PLANTEL, VINCULOS, actor, cedula
from tests.test_api import URL, cliente, fila, interno, padre, redis_falso  # noqa: F401
from tests.test_autorizaciones import ADMIN, PADRE, aprobar, guardada, titular

pytestmark = pytest.mark.django_db

BLOQUEOS = "/api/v1/cuidadores/bloqueos/"


def bloquear(numero=1, estudiante_id=ESTUDIANTE, quien=ADMIN, motivo="Medida cautelar"):
    return b.bloquear(quien, estudiante_id=estudiante_id, cedula=cedula(numero), motivo=motivo)


@pytest.fixture
def auditados(monkeypatch):
    eventos = []
    monkeypatch.setattr(b, "publicar_evento_auditoria", lambda **evento: eventos.append(evento))
    return eventos


# --- Registrar y levantar ---


def test_el_colegio_bloquea_y_levanta(auditados, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        bloqueo = b.bloquear(ADMIN, estudiante_id=ESTUDIANTE, cedula=f" {cedula(1)} ", motivo=" Orden judicial ")
    assert (bloqueo.institucion_id, bloqueo.cedula, bloqueo.motivo, bloqueo.activa) == (
        PLANTEL, cedula(1), "Orden judicial", True
    )
    assert bloqueo.registrada_por_id == 10
    assert b.esta_bloqueada(PLANTEL, ESTUDIANTE, cedula(1))
    with django_capture_on_commit_callbacks(execute=True):
        assert b.levantar(ADMIN, bloqueo.pk).activa is False
    assert not b.esta_bloqueada(PLANTEL, ESTUDIANTE, cedula(1))
    assert [(e["tipo"], e["detalle"]["bloqueo_id"], e["categoria"]) for e in auditados] == [
        ("persona.bloqueada", bloqueo.pk, "OPERATIVA"),
        ("persona.desbloqueada", bloqueo.pk, "OPERATIVA"),
    ]
    # La bitácora no recibe la cédula ni el motivo.
    assert cedula(1) not in str(auditados) and "judicial" not in str(auditados)


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "PADRE", "GUARDIA", "CUIDADOR_FIJO"])
def test_solo_el_colegio_bloquea(rol):
    with pytest.raises(PermisoDenegado):
        bloquear(quien=actor(rol=rol))
    with pytest.raises(PermisoDenegado):
        b.visibles(actor(rol=rol))


def test_bloquear_y_levantar_exigen_step_up():
    sin = actor(rol="ADMIN_ESCOLAR", step_up=False)
    with pytest.raises(ReautenticacionRequerida):
        bloquear(quien=sin)
    pk = bloquear().pk
    with pytest.raises(ReautenticacionRequerida):
        b.levantar(sin, pk)


@pytest.mark.parametrize(("cambio", "campo"), [({"cedula": "1700000000"}, "cedula"), ({"motivo": "  "}, "motivo")])
def test_datos_invalidos(cambio, campo):
    datos = {"estudiante_id": ESTUDIANTE, "cedula": cedula(1), "motivo": "x", **cambio}
    with pytest.raises(ValidationError) as error:
        b.bloquear(ADMIN, **datos)
    assert campo in error.value.message_dict
    assert not PersonaBloqueada.objects.exists()


def test_no_se_repite_un_bloqueo_activo(auditados, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        primero = bloquear()
        with pytest.raises(b.BloqueoDuplicado):
            bloquear()
    assert len(auditados) == 1
    b.levantar(ADMIN, primero.pk)
    with pytest.raises(b.BloqueoInactivo):
        b.levantar(ADMIN, primero.pk)
    assert bloquear().pk != primero.pk
    assert bloquear(estudiante_id=6).estudiante_id == 6


def test_otro_plantel_no_ve_ni_levanta():
    pk = bloquear().pk
    ajeno = actor(rol="ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    with pytest.raises(b.BloqueoNoEncontrado):
        b.obtener(ajeno, pk)
    with pytest.raises(b.BloqueoNoEncontrado):
        b.levantar(ajeno, pk)
    assert not b.esta_bloqueada(OTRO_PLANTEL, ESTUDIANTE, cedula(1))


# --- Efecto sobre las autorizaciones ---


def test_no_se_solicita_ni_crea_para_una_persona_bloqueada(solicitar, temporal, almacen):
    bloquear(1)
    for alta in (solicitar, temporal):
        with pytest.raises(a.PersonaBloqueadaError):
            alta(1)
    assert not almacen.objetos and not Cuidador.objects.exists()
    # Otra persona, u otro estudiante, no se ven afectados.
    assert solicitar(2).estado == "PENDIENTE"


def test_no_se_aprueba_a_una_persona_bloqueada(solicitar):
    pendiente = solicitar(1)
    bloqueo = bloquear(1)
    with pytest.raises(a.PersonaBloqueadaError):
        aprobar(pendiente)
    assert guardada(pendiente).estado == "PENDIENTE"
    b.levantar(ADMIN, bloqueo.pk)
    assert guardada(aprobar(pendiente)).estado == "APROBADA"


def test_un_padre_bloqueado_no_recibe_su_pase():
    b.bloquear(ADMIN, estudiante_id=ESTUDIANTE, cedula=cedula(50), motivo="Medida cautelar")
    with pytest.raises(a.PersonaBloqueadaError):
        titular()
    assert titular(estudiante_id=6).estado == "APROBADA"


def test_una_autorizacion_bloqueada_se_puede_revocar(temporal):
    fila_ = temporal(1)
    bloquear(1)
    assert a.revocar(PADRE, fila_.pk, vinculos=VINCULOS).estado == "REVOCADO"


# --- Verificación para ms-retiros ---


def verificar(autorizacion, institucion_id=PLANTEL):
    return a.verificar(institucion_id=institucion_id, autorizacion_id=autorizacion.pk)


def test_verificacion(solicitar, temporal, monkeypatch):
    vigente, pendiente, revocada, pase = temporal(1), solicitar(2), temporal(3), titular()
    a.revocar(PADRE, revocada.pk, vinculos=VINCULOS)
    resultado = verificar(vigente)
    assert (resultado["puede_retirar"], resultado["motivo"], resultado["tipo"]) == (True, "VIGENTE", "TEMPORAL")
    assert resultado["solicitada_por_perfil_id"] == vigente.solicitada_por_perfil_id
    assert verificar(pase)["puede_retirar"] is True
    for fila_ in (pendiente, revocada):
        assert (verificar(fila_)["puede_retirar"], verificar(fila_)["motivo"]) == (False, "NO_VIGENTE")
    ahora = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: ahora + timedelta(days=1))
    assert verificar(vigente)["motivo"] == "NO_VIGENTE"


def test_verificacion_con_persona_bloqueada(temporal):
    vigente, pase = temporal(1), titular()
    bloqueo = bloquear(1)
    b.bloquear(ADMIN, estudiante_id=ESTUDIANTE, cedula=cedula(50), motivo="Medida cautelar")
    for fila_ in (vigente, pase):
        assert (verificar(fila_)["puede_retirar"], verificar(fila_)["motivo"]) == (False, "PERSONA_BLOQUEADA")
    # La autorización no cambia: al levantar el bloqueo vuelve a valer.
    assert guardada(vigente).estado == "APROBADA"
    b.levantar(ADMIN, bloqueo.pk)
    assert verificar(vigente)["puede_retirar"] is True


def test_verificacion_con_firma_alterada(temporal):
    fila_ = temporal(1)
    AutorizacionCuidador.objects.filter(pk=fila_.pk).update(estudiante_id=6)
    assert (verificar(fila_)["puede_retirar"], verificar(fila_)["motivo"]) == (False, "FIRMA_INVALIDA")


def test_verificacion_de_otro_plantel(temporal):
    with pytest.raises(a.AutorizacionNoEncontrada):
        verificar(temporal(1), institucion_id=OTRO_PLANTEL)


# --- HTTP ---


def test_endpoints_de_bloqueos():
    datos = {"estudiante_id": 5, "cedula": cedula(1), "motivo": "Orden judicial"}
    creado = cliente().post(BLOQUEOS, datos, format="json")
    assert creado.status_code == 201, creado.json()
    pk = creado.json()["id"]
    assert creado.json()["activa"] is True
    assert cliente().post(BLOQUEOS, datos, format="json").status_code == 409
    lectura = cliente(step_up=False)
    assert [x["id"] for x in lectura.get(BLOQUEOS).json()["results"]] == [pk]
    assert lectura.get(BLOQUEOS, {"activa": "false"}).json()["results"] == []
    assert lectura.get(BLOQUEOS, {"estudiante_id": 6}).json()["results"] == []
    assert lectura.get(f"{BLOQUEOS}{pk}/").json()["cedula"] == cedula(1)
    levantado = cliente().post(f"{BLOQUEOS}{pk}/levantar/")
    assert (levantado.status_code, levantado.json()["activa"]) == (200, False)
    assert cliente().post(f"{BLOQUEOS}{pk}/levantar/").status_code == 409


def test_permisos_de_bloqueos():
    pk = bloquear().pk
    datos = {"estudiante_id": 5, "cedula": cedula(2), "motivo": "x"}
    for api in (padre(), cliente(rol="GUARDIA"), cliente(rol="ADMIN_SISTEMA", institucion_id=None)):
        respuestas = [api.get(BLOQUEOS), api.get(f"{BLOQUEOS}{pk}/"), api.post(BLOQUEOS, datos, format="json")]
        assert [r.status_code for r in respuestas] == [403] * 3
    sin_step_up = cliente(step_up=False)
    assert sin_step_up.post(BLOQUEOS, datos, format="json").status_code == 403
    assert sin_step_up.post(f"{BLOQUEOS}{pk}/levantar/").status_code == 403
    ajeno = cliente(institucion_id=OTRO_PLANTEL)
    assert ajeno.get(f"{BLOQUEOS}{pk}/").status_code == 404
    assert ajeno.post(f"{BLOQUEOS}{pk}/levantar/").status_code == 404


def test_el_cuerpo_no_cambia_el_plantel_ni_quien_registra():
    datos = {"estudiante_id": 5, "cedula": cedula(1), "motivo": "x", "institucion_id": 2, "registrada_por_id": 9,
             "activa": False}
    respuesta = cliente().post(BLOQUEOS, datos, format="json")
    bloqueo = PersonaBloqueada.objects.get(pk=respuesta.json()["id"])
    assert (bloqueo.institucion_id, bloqueo.registrada_por_id, bloqueo.activa) == (PLANTEL, 500, True)


@pytest.mark.parametrize(("campo", "valor"), [("cedula", "1700000000"), ("motivo", ""), ("estudiante_id", 0)])
def test_bloqueo_invalido_responde_400(campo, valor):
    datos = {"estudiante_id": 5, "cedula": cedula(1), "motivo": "x", campo: valor}
    respuesta = cliente().post(BLOQUEOS, datos, format="json")
    assert (respuesta.status_code, campo in respuesta.json()) == (400, True)


def test_el_listado_marca_las_autorizaciones_bloqueadas(django_assert_num_queries):
    libre, bloqueada = fila(1), fila(2)
    bloquear(2)
    with django_assert_num_queries(2):
        respuesta = cliente().get(URL)
    assert {x["id"]: x["bloqueada"] for x in respuesta.json()["results"]} == {libre.pk: False, bloqueada.pk: True}
    assert cliente().get(f"{URL}{bloqueada.pk}/").json()["bloqueada"] is True
    assert cliente().post(f"{URL}{bloqueada.pk}/revocar/").json()["bloqueada"] is True


VERIFICACION = "/api/v1/cuidadores/internos/autorizaciones/{}/verificacion/"


def test_verificacion_interna_por_http():
    vigente = fila(1)
    ruta = VERIFICACION.format(vigente.pk)
    respuesta = interno().get(ruta, {"institucion_id": PLANTEL})
    assert respuesta.status_code == 200, respuesta.json()
    assert (respuesta.json()["puede_retirar"], respuesta.json()["motivo"]) == (True, "VIGENTE")
    assert respuesta.json()["solicitada_por_perfil_id"] == vigente.solicitada_por_perfil_id
    assert "cedula" not in respuesta.json()
    bloquear(1)
    assert interno().get(ruta, {"institucion_id": PLANTEL}).json()["motivo"] == "PERSONA_BLOQUEADA"
    assert interno().get(ruta, {"institucion_id": OTRO_PLANTEL}).status_code == 404
    assert interno().get(ruta).status_code == 400


def test_la_verificacion_exige_el_token_de_servicio():
    ruta = VERIFICACION.format(fila(1).pk)
    assert cliente().get(ruta, {"institucion_id": PLANTEL}).status_code == 401
    assert interno("equivocado").get(ruta, {"institucion_id": PLANTEL}).status_code == 401
