"""BE-1.7 (#18) / BE-1.5 (#16): criterios transversales de contrato y autorización en ms-instituciones.

Verifica de punta a punta por HTTP:
- El contrato publicado `contracts/openapi-ms-instituciones.yaml` coincide con el código y no expone
  `institucion_id`, `rol` ni `usuario_id` como campos escribibles en cuerpos de rutas públicas/autenticadas.
- `ADMIN_SISTEMA` recibe 403 sobre datos escolares (`mi-institucion`, `cursos`, `puertas`) y 401 si su JWT
  incluye `institucion_id`.
- El body nunca altera `institucion_id`, `rol` ni `usuario_id` al administrar la ficha, cursos, puertas
  o el ciclo de vida del plantel.
"""
from datetime import time
from pathlib import Path

import pytest
import yaml
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from instituciones.models import Curso, Institucion, Puerta
from tests.conftest import emitir_jwt

pytestmark = pytest.mark.django_db

CONTRATO = Path(__file__).resolve().parents[3] / "contracts" / "openapi-ms-instituciones.yaml"
INSTITUCIONES_URL = "/api/v1/instituciones/"
MI_INSTITUCION_URL = "/api/v1/instituciones/mi-institucion/"
CURSOS_URL = "/api/v1/instituciones/cursos/"
PUERTAS_URL = "/api/v1/instituciones/puertas/"

AJENOS = {
    "institucion_id": 9999,
    "rol": "ADMIN_SISTEMA",
    "usuario_id": 8888,
    "creada_por_id": 8888,
    "resuelta_por_id": 8888,
}


def _cliente(**jwt_kwargs) -> APIClient:
    api = APIClient()
    token, _ = emitir_jwt(**jwt_kwargs)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def _crear_institucion_activa(ruc: str = "1790012345001", correo: str = "activa@colegio.edu.ec") -> Institucion:
    return Institucion.objects.create(
        nombre="Unidad Educativa Central",
        ruc=ruc,
        direccion="Av. Patria 100",
        telefono="022555111",
        correo=correo,
        responsable="Elena Ruiz",
        estado=Institucion.Estado.ACTIVA,
        creada_por_id=101,
    )


# --- ADMIN_SISTEMA recibe 403 sobre datos escolares ---


def test_admin_sistema_recibe_403_sobre_datos_escolares():
    inst = _crear_institucion_activa()
    curso = Curso.objects.create(institucion=inst, nombre="4to A", hora_salida=time(13, 0))
    puerta = Puerta.objects.create(institucion=inst, nombre="Puerta Norte")

    # Según contracts/jwt.md, ADMIN_SISTEMA nunca lleva institucion_id; si lleva uno, el JWT es inválido (401).
    token_con_plantel = _cliente(rol="ADMIN_SISTEMA", institucion_id=inst.pk, step_up=True)
    assert token_con_plantel.get(INSTITUCIONES_URL).status_code == 401

    admin_sys = _cliente(rol="ADMIN_SISTEMA", institucion_id=None, step_up=True)
    peticiones = [
        ("get", MI_INSTITUCION_URL, None),
        ("patch", MI_INSTITUCION_URL, {"nombre": "Intento Global"}),
        ("get", CURSOS_URL, None),
        ("post", CURSOS_URL, {"nombre": "5to B", "hora_salida": "13:15:00"}),
        ("get", f"{CURSOS_URL}{curso.pk}/", None),
        ("patch", f"{CURSOS_URL}{curso.pk}/", {"nombre": "Modificado"}),
        ("delete", f"{CURSOS_URL}{curso.pk}/", None),
        ("get", PUERTAS_URL, None),
        ("post", PUERTAS_URL, {"nombre": "Puerta Sur"}),
        ("get", f"{PUERTAS_URL}{puerta.pk}/", None),
        ("patch", f"{PUERTAS_URL}{puerta.pk}/", {"nombre": "Puerta Alterada"}),
        ("delete", f"{PUERTAS_URL}{puerta.pk}/", None),
    ]

    for metodo, ruta, datos in peticiones:
        respuesta = getattr(admin_sys, metodo)(ruta, datos, format="json")
        assert respuesta.status_code == 403, (metodo, ruta, respuesta.status_code, respuesta.data)

    # La ruta interna no acepta JWT de usuario.
    assert admin_sys.get(f"{INSTITUCIONES_URL}internos/{inst.pk}/nombre/").status_code == 401

    inst.refresh_from_db()
    curso.refresh_from_db()
    puerta.refresh_from_db()
    assert inst.nombre == "Unidad Educativa Central"
    assert curso.activo is True
    assert puerta.activa is True


# --- El body no cambia institucion_id, rol ni usuario_id ---


def test_el_body_no_cambia_institucion_id_rol_ni_usuario_id():
    inst_1 = _crear_institucion_activa(ruc="1790012345001", correo="uno@colegio.edu.ec")
    inst_2 = _crear_institucion_activa(ruc="1790012346001", correo="dos@colegio.edu.ec")

    admin_escolar = _cliente(rol="ADMIN_ESCOLAR", institucion_id=inst_1.pk, sub="20", step_up=True)
    padre = _cliente(rol="PADRE", institucion_id=inst_1.pk, sub="55", step_up=True)

    # 1. Crear curso y puerta con claims ajenos en el body: siempre pertenecen a inst_1.
    resp_curso = admin_escolar.post(
        CURSOS_URL,
        {"nombre": "6to A", "hora_salida": "13:30:00", **AJENOS, "institucion_id": inst_2.pk},
        format="json",
    )
    assert resp_curso.status_code == 201, resp_curso.json()
    curso = Curso.objects.get(pk=resp_curso.json()["id"])
    assert curso.institucion_id == inst_1.pk

    resp_puerta = admin_escolar.post(
        PUERTAS_URL,
        {"nombre": "Puerta Principal", **AJENOS, "institucion_id": inst_2.pk},
        format="json",
    )
    assert resp_puerta.status_code == 201, resp_puerta.json()
    puerta = Puerta.objects.get(pk=resp_puerta.json()["id"])
    assert puerta.institucion_id == inst_1.pk

    # 2. Editar curso, puerta y ficha con claims ajenos: no cambia institucion_id ni permite escalar rol.
    assert (
        admin_escolar.patch(
            f"{CURSOS_URL}{curso.pk}/",
            {"nombre": "6to A Actualizado", **AJENOS, "institucion_id": inst_2.pk},
            format="json",
        ).status_code
        == 200
    )
    curso.refresh_from_db()
    assert curso.institucion_id == inst_1.pk

    assert (
        admin_escolar.patch(
            f"{PUERTAS_URL}{puerta.pk}/",
            {"nombre": "Puerta Este", **AJENOS, "institucion_id": inst_2.pk},
            format="json",
        ).status_code
        == 200
    )
    puerta.refresh_from_db()
    assert puerta.institucion_id == inst_1.pk

    # 3. Ni ADMIN_ESCOLAR ni PADRE pueden escalar a ADMIN_SISTEMA ni aprobar/suspender inyectando rol en body.
    assert admin_escolar.post(f"{INSTITUCIONES_URL}{inst_2.pk}/suspender/", AJENOS, format="json").status_code == 403
    assert (
        padre.post(
            CURSOS_URL,
            {"nombre": "Hack", "hora_salida": "12:00:00", "rol": "ADMIN_ESCOLAR", "institucion_id": inst_1.pk},
            format="json",
        ).status_code
        == 403
    )
    assert (
        padre.patch(
            MI_INSTITUCION_URL,
            {"nombre": "Hack", "rol": "ADMIN_ESCOLAR", "usuario_id": 20},
            format="json",
        ).status_code
        == 403
    )


# --- OpenAPI publicado ---


def test_el_contrato_publicado_esta_al_dia():
    publicado = yaml.safe_load(CONTRATO.read_text(encoding="utf-8"))
    generado = SchemaGenerator().get_schema(request=None, public=True)
    assert yaml.safe_load(yaml.safe_dump(generado, allow_unicode=True)) == publicado, (
        "Regenere contracts/openapi-ms-instituciones.yaml con `manage.py spectacular`."
    )


def test_el_contrato_no_acepta_plantel_rol_ni_usuario_en_el_body():
    contrato = yaml.safe_load(CONTRATO.read_text(encoding="utf-8"))
    esquemas = contrato["components"]["schemas"]
    prohibidos = {"institucion_id", "rol", "usuario_id"}

    for ruta, operaciones in contrato["paths"].items():
        if "/internos/" in ruta or not ruta.startswith("/api/"):
            continue
        for metodo, operacion in operaciones.items():
            for contenido in operacion.get("requestBody", {}).get("content", {}).values():
                schema = contenido.get("schema", {})
                if "$ref" in schema:
                    nombre = schema["$ref"].rsplit("/", 1)[-1]
                    props = esquemas[nombre].get("properties", {})
                else:
                    props = schema.get("properties", {})
                escribibles = {
                    campo for campo, definicion in props.items() if not definicion.get("readOnly")
                }
                assert not (escribibles & prohibidos), (metodo, ruta, escribibles & prohibidos)
