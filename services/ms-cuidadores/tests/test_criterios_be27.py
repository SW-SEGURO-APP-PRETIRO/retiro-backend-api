"""BE-2.7 (#30): criterios de aceptación de ms-cuidadores, de punta a punta por HTTP.

Cada prueba recorre un criterio completo con tokens RS256, como lo usarían el padre, el colegio y
ms-retiros. La parte de ms-estudiantes se prueba en ese servicio.
"""
from pathlib import Path

import pytest
import yaml
from django.core.management import call_command
from drf_spectacular.generators import SchemaGenerator

from cuidadores import autorizaciones, puertos
from cuidadores.autorizaciones import _crear
from cuidadores.models import AutorizacionCuidador, Cuidador, PersonaBloqueada
from shared.fotos_documento import MAGIC_PNG, descifrar_foto_documento
from tests.conftest import OTRO_PLANTEL, PLANTEL, cedula
from tests.test_api import (  # noqa: F401
    PADRE,
    URL,
    Cuentas,
    alta_fijo,
    alta_temporal,
    almacen,
    cliente,
    fila,
    interno,
    padre,
    redis_falso,
    vinculados,
)

pytestmark = pytest.mark.django_db

BLOQUEOS = "/api/v1/cuidadores/bloqueos/"
VERIFICACION = "/api/v1/cuidadores/internos/autorizaciones/{}/verificacion/"
CONTRATO = Path(__file__).resolve().parents[3] / "contracts" / "openapi-ms-cuidadores.yaml"


def creada(respuesta):
    assert respuesta.status_code == 201, respuesta.json()
    return respuesta.json()["id"]


def motivo(autorizacion_id):
    respuesta = interno().get(VERIFICACION.format(autorizacion_id), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 200, respuesta.json()
    return respuesta.json()["motivo"]


# --- Cupo de 5: la solicitud pendiente no lo ocupa ---


def test_cupo_de_5_y_la_pendiente_no_lo_ocupa(vinculados, monkeypatch):
    monkeypatch.setattr(puertos, "cuentas", lambda token: Cuentas())
    pendiente = creada(padre().post(f"{URL}fijos/", alta_fijo(1), format="multipart"))
    temporales = [creada(padre().post(f"{URL}temporales/", alta_temporal(n), format="multipart")) for n in range(2, 7)]

    sexto = padre().post(f"{URL}temporales/", alta_temporal(7), format="multipart")
    assert sexto.status_code == 409
    assert cliente().post(f"{URL}{pendiente}/aprobar/").status_code == 409
    assert AutorizacionCuidador.objects.get(pk=pendiente).estado == "PENDIENTE"

    # Al liberar un lugar, la pendiente ya se puede aprobar.
    assert cliente().post(f"{URL}{temporales[0]}/revocar/").status_code == 200
    assert cliente().post(f"{URL}{pendiente}/aprobar/").status_code == 200
    assert padre().post(f"{URL}temporales/", alta_temporal(7), format="multipart").status_code == 409


def test_el_pase_del_padre_no_ocupa_el_cupo(vinculados):
    titular = {"institucion_id": PLANTEL, "estudiante_id": 5, "perfil_id": PADRE, "cedula": cedula(50),
               "nombres": "Luis", "apellidos": "Mena"}
    assert interno().post("/api/v1/cuidadores/internos/titulares/", titular, format="json").status_code == 200
    for n in range(1, 6):
        creada(padre().post(f"{URL}temporales/", alta_temporal(n), format="multipart"))
    assert AutorizacionCuidador.objects.filter(estado="APROBADA").count() == 6


# --- Bloqueo ---


def test_el_bloqueo_impide_autorizar_y_retirar(vinculados, almacen):
    vigente = creada(padre().post(f"{URL}temporales/", alta_temporal(1), format="multipart"))
    assert motivo(vigente) == "VIGENTE"

    bloqueo = creada(cliente().post(BLOQUEOS, {"estudiante_id": 5, "cedula": cedula(1), "motivo": "Orden"},
                                    format="json"))
    creada(cliente().post(BLOQUEOS, {"estudiante_id": 5, "cedula": cedula(2), "motivo": "Orden"}, format="json"))
    assert motivo(vigente) == "PERSONA_BLOQUEADA"
    assert cliente().get(f"{URL}{vigente}/").json()["bloqueada"] is True

    fotos = len(almacen.objetos)
    assert padre().post(f"{URL}fijos/", alta_fijo(2), format="multipart").status_code == 409
    assert padre().post(f"{URL}temporales/", alta_temporal(2), format="multipart").status_code == 409
    assert len(almacen.objetos) == fotos  # no se guarda la foto de una persona bloqueada

    assert cliente().post(f"{BLOQUEOS}{bloqueo}/levantar/").status_code == 200
    assert motivo(vigente) == "VIGENTE"


def test_el_bloqueo_es_solo_para_ese_estudiante():
    otro_estudiante = fila(1, estudiante_id=6)
    creada(cliente().post(BLOQUEOS, {"estudiante_id": 5, "cedula": cedula(1), "motivo": "Orden"}, format="json"))
    assert motivo(otro_estudiante.pk) == "VIGENTE"


# --- Revocación por estudiante ---


def test_revocar_para_un_estudiante_no_afecta_a_otro(monkeypatch, django_capture_on_commit_callbacks):
    publicados = []
    monkeypatch.setattr(autorizaciones.event_bus, "publicar", lambda cola, evento: publicados.append(evento))
    del_5 = fila(1)
    del_6 = _crear(del_5.cuidador, 6, PADRE, "APROBADA")

    with django_capture_on_commit_callbacks(execute=True):
        assert cliente().post(f"{URL}{del_5.pk}/revocar/").status_code == 200
    assert (motivo(del_5.pk), motivo(del_6.pk)) == ("NO_VIGENTE", "VIGENTE")
    assert [(e["autorizacion_id"], e["estudiante_id"]) for e in publicados] == [(del_5.pk, 5)]


# --- Fotos cifradas y su eliminación ---


def test_la_foto_se_guarda_cifrada_y_se_elimina(vinculados, almacen):
    temporal = creada(padre().post(f"{URL}temporales/", alta_temporal(1), format="multipart"))
    rechazado = creada(padre().post(f"{URL}fijos/", alta_fijo(2), format="multipart"))
    assert len(almacen.objetos) == 2
    for objeto in almacen.objetos.values():
        assert not objeto.startswith(MAGIC_PNG)  # en el almacén no hay una imagen legible
        imagen, tipo = descifrar_foto_documento(objeto)
        assert imagen.startswith(MAGIC_PNG) and tipo == "image/png"

    # Mientras alguna siga pendiente o vigente, se conserva.
    call_command("aplicar_retencion")
    assert len(almacen.objetos) == 2

    assert cliente().post(f"{URL}{temporal}/revocar/").status_code == 200
    assert cliente().post(f"{URL}{rechazado}/rechazar/", {"motivo": "No coincide"}, format="json").status_code == 200
    call_command("aplicar_retencion")
    assert almacen.objetos == {}
    assert set(Cuidador.objects.values_list("foto_documento_key", flat=True)) == {""}


# --- ADMIN_SISTEMA recibe 403 ---


def rutas(pk, bloqueo):
    return [
        ("get", URL, None),
        ("get", f"{URL}{pk}/", None),
        ("post", f"{URL}fijos/", alta_fijo()),
        ("post", f"{URL}temporales/", alta_temporal()),
        ("post", f"{URL}{pk}/aprobar/", None),
        ("post", f"{URL}{pk}/rechazar/", None),
        ("post", f"{URL}{pk}/revocar/", None),
        ("get", BLOQUEOS, None),
        ("post", BLOQUEOS, {"estudiante_id": 5, "cedula": cedula(3), "motivo": "x"}),
        ("get", f"{BLOQUEOS}{bloqueo}/", None),
        ("post", f"{BLOQUEOS}{bloqueo}/levantar/", None),
    ]


def test_admin_sistema_recibe_403_en_todas_las_rutas():
    pk = fila(1, estado="PENDIENTE").pk
    bloqueo = PersonaBloqueada.objects.create(
        institucion_id=PLANTEL, estudiante_id=5, cedula=cedula(2), motivo="x", registrada_por_id=1
    ).pk
    # Su JWT no lleva plantel (contracts/jwt.md); con uno, el token mismo es inválido (401).
    api = cliente(rol="ADMIN_SISTEMA", institucion_id=None)
    assert cliente(rol="ADMIN_SISTEMA").get(URL).status_code == 401
    for metodo, ruta, datos in rutas(pk, bloqueo):
        formato = "multipart" if ruta.endswith(("fijos/", "temporales/")) else "json"
        respuesta = getattr(api, metodo)(ruta, datos, format=formato)
        assert respuesta.status_code == 403, (metodo, ruta, respuesta.status_code)
    # Las rutas internas no aceptan su JWT.
    assert api.get(VERIFICACION.format(pk), {"institucion_id": PLANTEL}).status_code == 401
    assert AutorizacionCuidador.objects.get(pk=pk).estado == "PENDIENTE"
    assert PersonaBloqueada.objects.get(pk=bloqueo).activa


# --- El body no cambia institucion_id, rol ni usuario_id ---

AJENOS = {"institucion_id": OTRO_PLANTEL, "rol": "ADMIN_ESCOLAR", "usuario_id": 999, "perfil_id": 999,
          "solicitada_por_perfil_id": 999, "estado": "APROBADA", "registrada_por_id": 999}


def test_el_body_no_cambia_el_plantel_el_rol_ni_el_usuario(vinculados, monkeypatch):
    monkeypatch.setattr(puertos, "cuentas", lambda token: Cuentas())
    fijo = creada(padre().post(f"{URL}fijos/", alta_fijo(1, **AJENOS), format="multipart"))
    temporal = creada(padre().post(f"{URL}temporales/", alta_temporal(2, **AJENOS), format="multipart"))
    bloqueo = creada(cliente().post(BLOQUEOS, {"estudiante_id": 5, "cedula": cedula(3), "motivo": "x", **AJENOS},
                                    format="json"))

    for pk in (fijo, temporal):
        autorizacion = AutorizacionCuidador.objects.select_related("cuidador").get(pk=pk)
        assert (autorizacion.institucion_id, autorizacion.solicitada_por_perfil_id) == (PLANTEL, PADRE)
        assert autorizacion.cuidador.institucion_id == PLANTEL and autorizacion.cuidador.perfil_id is None
    assert AutorizacionCuidador.objects.get(pk=fijo).estado == "PENDIENTE"
    guardado = PersonaBloqueada.objects.get(pk=bloqueo)
    assert (guardado.institucion_id, guardado.registrada_por_id) == (PLANTEL, 500)

    # El rol sale del JWT: un padre no aprueba ni bloquea aunque el body diga otra cosa.
    assert padre().post(f"{URL}{fijo}/aprobar/", AJENOS, format="json").status_code == 403
    assert padre().post(BLOQUEOS, {"estudiante_id": 5, "cedula": cedula(4), "motivo": "x", **AJENOS},
                        format="json").status_code == 403
    # Al aprobar, el colegio tampoco cambia el plantel ni el perfil del fijo.
    aprobada = cliente().post(f"{URL}{fijo}/aprobar/", AJENOS, format="json")
    assert aprobada.status_code == 200
    cuidador = Cuidador.objects.get(autorizaciones__pk=fijo)
    assert (cuidador.institucion_id, cuidador.perfil_id) == (PLANTEL, 77)


# --- OpenAPI publicado ---


def test_el_contrato_publicado_esta_al_dia():
    publicado = yaml.safe_load(CONTRATO.read_text(encoding="utf-8"))
    generado = SchemaGenerator().get_schema(request=None, public=True)
    assert yaml.safe_load(yaml.safe_dump(generado, allow_unicode=True)) == publicado, (
        "Regenere contracts/openapi-ms-cuidadores.yaml con `manage.py spectacular`."
    )


def test_el_contrato_no_acepta_plantel_rol_ni_usuario_en_el_body():
    contrato = yaml.safe_load(CONTRATO.read_text(encoding="utf-8"))
    esquemas = contrato["components"]["schemas"]
    for ruta, operaciones in contrato["paths"].items():
        if "/internos/" in ruta or not ruta.startswith("/api/"):
            continue  # las internas reciben el plantel de otro servicio; /health es pública
        for metodo, operacion in operaciones.items():
            for contenido in operacion.get("requestBody", {}).get("content", {}).values():
                nombre = contenido["schema"]["$ref"].rsplit("/", 1)[-1]
                propias = {
                    campo for campo, definicion in esquemas[nombre]["properties"].items()
                    if not definicion.get("readOnly")
                }
                assert not propias & {"institucion_id", "rol", "usuario_id"}, (metodo, ruta)
            assert {"401", "403"} <= set(operacion["responses"]), (metodo, ruta)
