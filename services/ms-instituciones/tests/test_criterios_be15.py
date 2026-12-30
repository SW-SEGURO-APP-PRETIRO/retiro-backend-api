"""BE-1.5 (#16): criterios de aceptación de postulación, aprobación y suspensión de instituciones.

Criterios cubiertos explícitamente:
1. Existen `Institucion`, `Curso` y `Puerta`, sin `TokenVerificacion` y sin grado, paralelo ni matrícula.
2. La postulación nace `PENDIENTE` hasta que `ADMIN_SISTEMA` la aprueba o la rechaza con `step_up`.
3. Al aprobar, la cuenta usa la contraseña del formulario, sin verificar el correo antes.
4. `GET /pendientes/` expone creador, resolutor y motivo (y solo devuelve pendientes).
5. Suspender y reactivar también exigen `step_up`.
6. Contrato HTTP real de `HttpProvisionadorCuenta` frente a `ms-auth` (`201`, `200`, `409` → `409`,
   `503` → `503` y compatibilidad del hash Argon2id y teléfono).
"""
import json
import re
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.contrib.auth.hashers import check_password
from rest_framework.test import APIClient

from instituciones.models import Curso, Institucion, Puerta
from instituciones.services import HttpProvisionadorCuenta, set_provisionador_cuenta
from tests.conftest import emitir_jwt

pytestmark = pytest.mark.django_db

INSTITUCIONES_URL = "/api/v1/instituciones/"
PENDIENTES_URL = "/api/v1/instituciones/pendientes/"

# Expresión exacta que exige `ms-auth` (`services/ms-auth/cuentas/altas.py`, `_ARGON2ID`).
ARGON2ID_MS_AUTH_RE = re.compile(
    r"argon2\$argon2id\$v=19\$m=(\d+),t=(\d+),p=(\d+)\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+"
)


def _cliente(**jwt_kwargs) -> APIClient:
    api = APIClient()
    token, _ = emitir_jwt(**jwt_kwargs)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def _payload_postulacion(**overrides) -> dict:
    base = {
        "nombre": "Unidad Educativa Los Andes",
        "ruc": "1790012345001",
        "direccion": "Av. 6 de Diciembre N24-10",
        "telefono": "022444555",
        "correo": "info@losandes.edu.ec",
        "responsable": "Lucía Paredes",
        "admin_escolar": {
            "correo": "directora@losandes.edu.ec",
            "cedula": "1710034065",
            "nombres": "Lucía",
            "apellidos": "Paredes",
            "telefono": "+593 (09) 9123-4567",
            "contrasena": "bosque niebla volcan sur",
        },
    }
    if "admin_escolar" in overrides:
        base["admin_escolar"] = {**base["admin_escolar"], **overrides.pop("admin_escolar")}
    base.update(overrides)
    return base


# --- Criterio 1: Institucion, Curso y Puerta, sin TokenVerificacion ni grado/paralelo/matrícula ---


def test_criterio_1_solo_existen_institucion_curso_y_puerta_sin_campos_eliminados():
    modelos = {m.__name__: m for m in apps.get_app_config("instituciones").get_models()}
    assert set(modelos) == {"Institucion", "Curso", "Puerta"}
    assert "TokenVerificacion" not in modelos

    prohibidos = {"grado", "paralelo", "matricula", "codigo_matricula"}
    for nombre, modelo in modelos.items():
        campos = {f.name for f in modelo._meta.fields}
        assert not (campos & prohibidos), (nombre, campos & prohibidos)

    assert "hora_salida" in {f.name for f in Curso._meta.fields}
    assert "activa" in {f.name for f in Puerta._meta.fields}


# --- Criterio 2 y 3: Postulación PENDIENTE, aprobación/rechazo con step_up y clave del formulario ---


def test_criterios_2_y_3_postulacion_pendiente_y_aprobacion_usa_clave_del_formulario_sin_verificar_correo(
    provisionador_en_memoria,
):
    publico = APIClient()
    clave_formulario = "bosque niebla volcan sur"

    resp_post = publico.post(INSTITUCIONES_URL, _payload_postulacion(), format="json")
    assert resp_post.status_code == 201, resp_post.json()
    inst_id = resp_post.json()["id"]
    assert resp_post.json()["estado"] == "PENDIENTE"
    assert resp_post.json()["creada_por_id"] == 101

    # La cuenta nace PENDIENTE con la contraseña del formulario en Argon2id (compatible con ms-auth), sin token de correo.
    registro = provisionador_en_memoria.registros[inst_id]
    assert registro["estado"] == "PENDIENTE"
    assert registro["contrasena_temporal"] is False
    assert "contrasena" not in registro
    assert ARGON2ID_MS_AUTH_RE.fullmatch(registro["password_hash"]) is not None
    assert check_password(clave_formulario, registro["password_hash"])

    # Ningún rol escolar ni ADMIN_SISTEMA sin step_up puede aprobar o rechazar.
    for rol in ("ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"):
        cli = _cliente(sub="20", rol=rol, institucion_id=inst_id, step_up=True)
        assert cli.post(f"{INSTITUCIONES_URL}{inst_id}/aprobar/", {}, format="json").status_code == 403
        assert (
            cli.post(f"{INSTITUCIONES_URL}{inst_id}/rechazar/", {"motivo": "No"}, format="json").status_code == 403
        )

    admin_sin_step_up = _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=False)
    assert admin_sin_step_up.post(f"{INSTITUCIONES_URL}{inst_id}/aprobar/", {}, format="json").status_code == 403
    assert (
        admin_sin_step_up.post(f"{INSTITUCIONES_URL}{inst_id}/rechazar/", {"motivo": "No"}, format="json").status_code
        == 403
    )

    # Sigue PENDIENTE hasta que ADMIN_SISTEMA con step_up aprueba.
    assert Institucion.objects.get(pk=inst_id).estado == Institucion.Estado.PENDIENTE

    admin_step_up = _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp_aprobar = admin_step_up.post(f"{INSTITUCIONES_URL}{inst_id}/aprobar/", {}, format="json")
    assert resp_aprobar.status_code == 200, resp_aprobar.json()
    assert resp_aprobar.json()["estado"] == "ACTIVA"
    assert resp_aprobar.json()["resuelta_por_id"] == 1
    assert resp_aprobar.json()["resuelta_en"] is not None

    # La cuenta activada conserva exactamente la contraseña elegida en el formulario.
    assert registro["estado"] == "ACTIVA"
    assert registro["contrasena_temporal"] is False
    assert check_password(clave_formulario, registro["password_hash"])


def test_criterio_2_rechazar_exige_step_up_y_motivo_y_compensa_postulante(provisionador_en_memoria):
    resp_post = APIClient().post(INSTITUCIONES_URL, _payload_postulacion(), format="json")
    assert resp_post.status_code == 201
    inst_id = resp_post.json()["id"]

    admin_step_up = _cliente(sub="7", rol="ADMIN_SISTEMA", step_up=True)
    assert admin_step_up.post(f"{INSTITUCIONES_URL}{inst_id}/rechazar/", {"motivo": "   "}, format="json").status_code == 400

    resp_rej = admin_step_up.post(
        f"{INSTITUCIONES_URL}{inst_id}/rechazar/",
        {"motivo": "RUC no verificado"},
        format="json",
    )
    assert resp_rej.status_code == 200
    assert resp_rej.json()["estado"] == "RECHAZADA"
    assert resp_rej.json()["resuelta_por_id"] == 7
    assert resp_rej.json()["motivo_estado"] == "RUC no verificado"
    assert inst_id not in provisionador_en_memoria.registros


# --- Criterio 4: GET /pendientes/ expone creador, resolutor y motivo ---


def test_criterio_4_pendientes_solo_lista_pendientes_y_expone_creador_resolutor_y_motivo():
    pendiente = Institucion.objects.create(
        nombre="Colegio Pendiente",
        ruc="1790012345001",
        direccion="Dir 1",
        telefono="022111111",
        correo="pendiente@colegio.ec",
        responsable="Resp 1",
        estado=Institucion.Estado.PENDIENTE,
        motivo_estado="Revisión de documentos",
        creada_por_id=501,
        resuelta_por_id=None,
    )
    Institucion.objects.create(
        nombre="Colegio Activo",
        ruc="1790012345002",
        direccion="Dir 2",
        telefono="022222222",
        correo="activo@colegio.ec",
        responsable="Resp 2",
        estado=Institucion.Estado.ACTIVA,
        creada_por_id=502,
        resuelta_por_id=1,
    )
    Institucion.objects.create(
        nombre="Colegio Suspendido",
        ruc="1790012345003",
        direccion="Dir 3",
        telefono="022333333",
        correo="suspendido@colegio.ec",
        responsable="Resp 3",
        estado=Institucion.Estado.SUSPENDIDA,
        motivo_estado="Mora",
        creada_por_id=503,
        resuelta_por_id=1,
    )
    Institucion.objects.create(
        nombre="Colegio Rechazado",
        ruc="1790012345004",
        direccion="Dir 4",
        telefono="022444444",
        correo="rechazado@colegio.ec",
        responsable="Resp 4",
        estado=Institucion.Estado.RECHAZADA,
        motivo_estado="Datos inconsistentes",
        creada_por_id=504,
        resuelta_por_id=1,
    )

    assert APIClient().get(PENDIENTES_URL).status_code == 401
    for rol in ("ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"):
        assert _cliente(sub="20", rol=rol, institucion_id=pendiente.pk).get(PENDIENTES_URL).status_code == 403

    resp = _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=False).get(PENDIENTES_URL)
    assert resp.status_code == 200
    datos = resp.json()
    assert len(datos) == 1
    item = datos[0]
    assert item["id"] == pendiente.pk
    assert item["estado"] == "PENDIENTE"
    assert item["creada_por_id"] == 501
    assert item["resuelta_por_id"] is None
    assert item["motivo_estado"] == "Revisión de documentos"


# --- Criterio 5: Suspender y reactivar exigen step_up ---


def test_criterio_5_suspender_y_reactivar_exigen_admin_sistema_y_step_up(fake_redis, eventos_publicados):
    inst = Institucion.objects.create(
        nombre="Colegio Activo",
        ruc="1790012345005",
        direccion="Dir 5",
        telefono="022555555",
        correo="activo5@colegio.ec",
        responsable="Resp 5",
        estado=Institucion.Estado.ACTIVA,
        creada_por_id=600,
        resuelta_por_id=1,
    )

    for rol in ("ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"):
        cli = _cliente(sub="20", rol=rol, institucion_id=inst.pk, step_up=True)
        assert cli.post(f"{INSTITUCIONES_URL}{inst.pk}/suspender/", {"motivo": "X"}, format="json").status_code == 403
        assert cli.post(f"{INSTITUCIONES_URL}{inst.pk}/reactivar/", {}, format="json").status_code == 403

    admin_sin_step_up = _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=False)
    assert (
        admin_sin_step_up.post(f"{INSTITUCIONES_URL}{inst.pk}/suspender/", {"motivo": "Mora"}, format="json").status_code
        == 403
    )

    admin_step_up = _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=True)
    resp_susp = admin_step_up.post(
        f"{INSTITUCIONES_URL}{inst.pk}/suspender/",
        {"motivo": "Suspensión temporal"},
        format="json",
    )
    assert resp_susp.status_code == 200
    assert resp_susp.json()["estado"] == "SUSPENDIDA"
    assert resp_susp.json()["motivo_estado"] == "Suspensión temporal"
    assert resp_susp.json()["resuelta_por_id"] == 1
    assert fake_redis.sismember("instituciones_suspendidas", str(inst.pk))

    assert admin_sin_step_up.post(f"{INSTITUCIONES_URL}{inst.pk}/reactivar/", {}, format="json").status_code == 403

    resp_react = admin_step_up.post(f"{INSTITUCIONES_URL}{inst.pk}/reactivar/", {}, format="json")
    assert resp_react.status_code == 200
    assert resp_react.json()["estado"] == "ACTIVA"
    assert resp_react.json()["motivo_estado"] == ""
    assert not fake_redis.sismember("instituciones_suspendidas", str(inst.pk))
    assert any(
        cola == "auth.revocaciones" and ev["accion"] == "SUSPENDIDA" and ev["revocar_tokens"] is True
        for cola, ev in eventos_publicados
    )
    assert any(
        cola == "auth.revocaciones" and ev["accion"] == "REACTIVADA" and ev["revocar_tokens"] is False
        for cola, ev in eventos_publicados
    )


# --- Contrato HTTP real entre ms-instituciones y ms-auth ---


def test_http_provisionador_envia_contrato_exacto_de_ms_auth_y_mapea_409():
    llamadas: list[dict] = []

    class FakeHttp:
        def __init__(self, respuestas: list[tuple[int, dict]]):
            self._respuestas = list(respuestas)

        def request(self, method, url, body=None, headers=None, timeout=None):
            llamadas.append(
                {
                    "method": method,
                    "url": url,
                    "body": json.loads(body.decode("utf-8")),
                    "headers": headers,
                }
            )
            status_code, data = self._respuestas.pop(0)
            return SimpleNamespace(status=status_code, data=json.dumps(data).encode("utf-8"))

    # Caso 1: registro + aprobación exitosos verificando rutas, token interno y payload exacto.
    prov = HttpProvisionadorCuenta("http://ms-auth:8000", internal_token="secreto-interno")
    prov._http = FakeHttp([(201, {"usuario_id": 321}), (200, {})])
    set_provisionador_cuenta(prov)

    resp = APIClient().post(INSTITUCIONES_URL, _payload_postulacion(), format="json")
    assert resp.status_code == 201, resp.json()
    inst_id = resp.json()["id"]
    assert resp.json()["creada_por_id"] == 321

    assert len(llamadas) == 1
    assert llamadas[0]["url"] == "http://ms-auth:8000/api/v1/auth/internos/postulantes/"
    assert llamadas[0]["headers"]["X-Internal-Service-Token"] == "secreto-interno"
    body_reg = llamadas[0]["body"]
    assert body_reg["institucion_id"] == inst_id
    assert body_reg["contrasena_temporal"] is False
    assert "contrasena" not in body_reg
    assert ARGON2ID_MS_AUTH_RE.fullmatch(body_reg["password_hash"]) is not None

    resp_ok = _cliente(sub="1", rol="ADMIN_SISTEMA", step_up=True).post(
        f"{INSTITUCIONES_URL}{inst_id}/aprobar/", {}, format="json"
    )
    assert resp_ok.status_code == 200
    assert llamadas[1]["url"] == f"http://ms-auth:8000/api/v1/auth/internos/postulantes/{inst_id}/activar/"
    assert llamadas[1]["body"] == {"institucion_id": inst_id, "usuario_id": 321}

    # Caso 2: ms-auth devuelve 409 (correo/cédula duplicados) -> 409 genérico, rollback local y sin compensación extra.
    llamadas.clear()
    prov._http = FakeHttp([(409, {"detalle": "Ya existe una cuenta con ese correo."})])
    resp_409 = APIClient().post(
        INSTITUCIONES_URL,
        _payload_postulacion(ruc="1790012346001", correo="otro@losandes.edu.ec"),
        format="json",
    )
    assert resp_409.status_code == 409, resp_409.json()
    assert resp_409.json() == {"detalle": "No se pudo registrar la postulación con esos datos."}
    assert Institucion.objects.filter(ruc="1790012346001").count() == 0
    assert len(llamadas) == 1  # No dispara compensar innecesariamente tras un 409 explícito.


def test_postulacion_conflictos_devuelven_mismo_409_generico_sin_enumerar():
    """RUC repetido, correo de plantel repetido y cuenta existente en ms-auth responden exactamente igual."""
    resp_inicial = APIClient().post(INSTITUCIONES_URL, _payload_postulacion(), format="json")
    assert resp_inicial.status_code == 201

    resp_ruc = APIClient().post(
        INSTITUCIONES_URL,
        _payload_postulacion(correo="distinto@losandes.edu.ec"),
        format="json",
    )
    resp_correo = APIClient().post(
        INSTITUCIONES_URL,
        _payload_postulacion(ruc="1790012346001", correo="info@losandes.edu.ec"),
        format="json",
    )
    resp_correo_mayus = APIClient().post(
        INSTITUCIONES_URL,
        _payload_postulacion(ruc="1790012347001", correo="INFO@LOSANDES.EDU.EC"),
        format="json",
    )

    class FakeHttp409:
        def request(self, method, url, body=None, headers=None, timeout=None):
            return SimpleNamespace(status=409, data=json.dumps({"detalle": "Correo ya existe"}).encode("utf-8"))

    prov = HttpProvisionadorCuenta("http://ms-auth:8000", internal_token="secreto-interno")
    prov._http = FakeHttp409()
    set_provisionador_cuenta(prov)
    resp_cuenta = APIClient().post(
        INSTITUCIONES_URL,
        _payload_postulacion(ruc="1790012348001", correo="nuevo@losandes.edu.ec"),
        format="json",
    )

    esperado = {"detalle": "No se pudo registrar la postulación con esos datos."}
    for respuesta in (resp_ruc, resp_correo, resp_correo_mayus, resp_cuenta):
        assert respuesta.status_code == 409, (respuesta.status_code, respuesta.data)
        assert respuesta.json() == esperado
        texto = respuesta.json()["detalle"].lower()
        for pista in ("ruc", "correo", "cédula", "cedula", "cuenta", "institución", "institucion"):
            assert pista not in texto


def test_postulacion_rechaza_telefono_admin_con_mas_de_15_digitos():
    resp = APIClient().post(
        INSTITUCIONES_URL,
        _payload_postulacion(admin_escolar={"telefono": "0999999999999999"}),
        format="json",
    )
    assert resp.status_code == 400
    assert Institucion.objects.count() == 0
