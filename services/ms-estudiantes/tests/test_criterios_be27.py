"""BE-2.7 (#30): criterios de aceptación de ms-estudiantes, de punta a punta por HTTP.

Complementa las pruebas de `ms-cuidadores/tests/test_criterios_be27.py` (PR #66):
- Contrato OpenAPI publicado al día y sin `institucion_id`, `rol` ni `usuario_id` escribibles.
- `ADMIN_SISTEMA` recibe 403 en todas las rutas de estudiantes, fotos y relaciones (y 401 si su JWT lleva `institucion_id`).
- El body no puede alterar `institucion_id`, `rol`, `usuario_id` ni `perfil_id` al crear o editar estudiantes o vínculos.
- Fotos de documento cifradas en almacén y eliminadas al inactivar o borrar.
- Revocación de vínculo por estudiante sin afectar a otros estudiantes del mismo padre.
"""
from datetime import date
from pathlib import Path

import pytest
import yaml
from django.core.files.uploadedfile import SimpleUploadedFile
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from estudiantes.models import Estudiante, RelacionPadreEstudiante
from shared.fotos_documento import MAGIC_PNG, descifrar_foto_documento
from tests.conftest import emitir_jwt, generar_png_bytes

pytestmark = pytest.mark.django_db

ESTUDIANTES_URL = "/api/v1/estudiantes/"
SIN_REPRESENTANTE_URL = "/api/v1/estudiantes/sin-representante/"
RELACIONES_URL = "/api/v1/estudiantes/relaciones-padre-estudiante/"
CONTRATO = Path(__file__).resolve().parents[3] / "contracts" / "openapi-ms-estudiantes.yaml"

PLANTEL = 1
OTRO_PLANTEL = 2
PADRE_VALIDO = 501
OTRO_PADRE = 502

AJENOS = {
    "institucion_id": OTRO_PLANTEL,
    "rol": "ADMIN_ESCOLAR",
    "usuario_id": 999,
    "perfil_id": 999,
    "sub": "999",
}


def _cliente(**jwt_kwargs) -> APIClient:
    api = APIClient()
    token, _ = emitir_jwt(**jwt_kwargs)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def _crear_estudiante(cedula: str = "1710034065", **overrides) -> Estudiante:
    datos = {
        "institucion_id": PLANTEL,
        "cedula": cedula,
        "nombres": "Lucía",
        "apellidos": "Mendoza",
        "fecha_nacimiento": date(2016, 5, 14),
        "curso_id": 3,
        "estado": Estudiante.Estado.ACTIVO,
    }
    datos.update(overrides)
    return Estudiante.objects.create(**datos)


# --- ADMIN_SISTEMA recibe 403 en todas las rutas ---


def test_admin_sistema_recibe_403_en_todas_las_rutas_de_estudiantes_y_relaciones():
    est = _crear_estudiante()
    rel = RelacionPadreEstudiante.objects.create(
        institucion_id=PLANTEL,
        padre_perfil_id=PADRE_VALIDO,
        estudiante=est,
        vigente=True,
    )

    # Según contracts/jwt.md, ADMIN_SISTEMA nunca lleva institucion_id; si lleva uno, el token es inválido (401).
    token_malformado = _cliente(rol="ADMIN_SISTEMA", institucion_id=PLANTEL, step_up=True)
    assert token_malformado.get(ESTUDIANTES_URL).status_code == 401

    admin_sys = _cliente(rol="ADMIN_SISTEMA", institucion_id=None, step_up=True)
    foto_upload = SimpleUploadedFile("doc.png", generar_png_bytes(), content_type="image/png")

    peticiones = [
        ("get", ESTUDIANTES_URL, None, "json"),
        (
            "post",
            ESTUDIANTES_URL,
            {
                "cedula": "1713175071",
                "nombres": "Mateo",
                "apellidos": "Paredes",
                "fecha_nacimiento": "2017-03-20",
                "curso_id": 3,
            },
            "json",
        ),
        ("get", SIN_REPRESENTANTE_URL, None, "json"),
        ("get", f"{ESTUDIANTES_URL}{est.pk}/", None, "json"),
        ("patch", f"{ESTUDIANTES_URL}{est.pk}/", {"nombres": "Alterado"}, "json"),
        ("get", f"{ESTUDIANTES_URL}{est.pk}/foto-documento/", None, "json"),
        ("put", f"{ESTUDIANTES_URL}{est.pk}/foto-documento/", {"foto": foto_upload}, "multipart"),
        ("delete", f"{ESTUDIANTES_URL}{est.pk}/foto-documento/", None, "json"),
        ("get", RELACIONES_URL, None, "json"),
        ("post", RELACIONES_URL, {"padre_perfil_id": OTRO_PADRE, "estudiante_id": est.pk}, "json"),
        ("get", f"{RELACIONES_URL}{rel.pk}/", None, "json"),
        ("post", f"{RELACIONES_URL}{rel.pk}/revocar/", None, "json"),
    ]

    for metodo, ruta, datos, formato in peticiones:
        respuesta = getattr(admin_sys, metodo)(ruta, datos, format=formato)
        assert respuesta.status_code == 403, (metodo, ruta, respuesta.status_code, respuesta.data)

    # Ninguna mutación tuvo efecto.
    est.refresh_from_db()
    rel.refresh_from_db()
    assert est.nombres == "Lucía"
    assert est.estado == Estudiante.Estado.ACTIVO
    assert est.foto_key is None
    assert rel.vigente is True


# --- El body no cambia institucion_id, rol ni usuario_id ---


def test_el_body_no_cambia_institucion_id_rol_ni_usuario_id_en_estudiantes_y_relaciones():
    admin_escolar = _cliente(rol="ADMIN_ESCOLAR", institucion_id=PLANTEL, sub="10", perfil_id=100, step_up=True)
    padre = _cliente(rol="PADRE", institucion_id=PLANTEL, sub="55", perfil_id=PADRE_VALIDO, step_up=True)

    # 1. Alta de estudiante ignorando claims inyectados en el body.
    resp_crear = admin_escolar.post(
        ESTUDIANTES_URL,
        {
            "cedula": "1710034065",
            "nombres": "Sofía",
            "apellidos": "Rojas",
            "fecha_nacimiento": "2016-08-10",
            "curso_id": 3,
            **AJENOS,
        },
        format="json",
    )
    assert resp_crear.status_code == 201, resp_crear.json()
    est_id = resp_crear.json()["id"]
    est = Estudiante.objects.get(pk=est_id)
    assert est.institucion_id == PLANTEL

    # 2. Edición de estudiante ignorando claims inyectados en el body.
    resp_editar = admin_escolar.patch(
        f"{ESTUDIANTES_URL}{est_id}/",
        {"nombres": "Sofía Elena", **AJENOS},
        format="json",
    )
    assert resp_editar.status_code == 200, resp_editar.json()
    est.refresh_from_db()
    assert est.institucion_id == PLANTEL
    assert est.nombres == "Sofía Elena"

    # 3. Creación de relación padre-estudiante ignorando claims del body.
    resp_rel = admin_escolar.post(
        RELACIONES_URL,
        {"padre_perfil_id": PADRE_VALIDO, "estudiante_id": est_id, **AJENOS},
        format="json",
    )
    assert resp_rel.status_code == 201, resp_rel.json()
    rel_id = resp_rel.json()["id"]
    rel = RelacionPadreEstudiante.objects.get(pk=rel_id)
    assert rel.institucion_id == PLANTEL
    assert rel.padre_perfil_id == PADRE_VALIDO

    # 4. Un PADRE no puede escalar a ADMIN_ESCOLAR ni crear/editar/revocar inyectando rol/usuario_id en el body.
    assert (
        padre.post(
            ESTUDIANTES_URL,
            {
                "cedula": "1713175071",
                "nombres": "No",
                "apellidos": "Permitido",
                "fecha_nacimiento": "2017-01-01",
                "curso_id": 3,
                **AJENOS,
            },
            format="json",
        ).status_code
        == 403
    )
    assert padre.patch(f"{ESTUDIANTES_URL}{est_id}/", {"nombres": "Hack", **AJENOS}, format="json").status_code == 403
    assert (
        padre.post(
            RELACIONES_URL,
            {"padre_perfil_id": OTRO_PADRE, "estudiante_id": est_id, **AJENOS},
            format="json",
        ).status_code
        == 403
    )
    assert padre.post(f"{RELACIONES_URL}{rel_id}/revocar/", AJENOS, format="json").status_code == 403

    # 5. Revocación válida mantiene institución intacta.
    assert admin_escolar.post(f"{RELACIONES_URL}{rel_id}/revocar/", AJENOS, format="json").status_code == 200
    rel.refresh_from_db()
    assert rel.institucion_id == PLANTEL
    assert rel.vigente is False


# --- Fotos cifradas y eliminación al inactivar ---


def test_foto_cifrada_en_almacen_y_eliminada_al_inactivar_estudiante(fake_storage):
    admin_escolar = _cliente(rol="ADMIN_ESCOLAR", institucion_id=PLANTEL, step_up=True)
    est = _crear_estudiante()

    archivo = SimpleUploadedFile("cedula.png", generar_png_bytes(), content_type="image/png")
    resp_put = admin_escolar.put(
        f"{ESTUDIANTES_URL}{est.pk}/foto-documento/",
        {"foto": archivo},
        format="multipart",
    )
    assert resp_put.status_code == 200, resp_put.json()
    est.refresh_from_db()
    assert est.foto_key and est.foto_key in fake_storage.objetos

    blob_cifrado = fake_storage.objetos[est.foto_key]
    assert not blob_cifrado.startswith(MAGIC_PNG)
    imagen_plana, content_type = descifrar_foto_documento(blob_cifrado)
    assert imagen_plana.startswith(MAGIC_PNG)
    assert content_type == "image/png"

    # Al inactivar con step_up se elimina el objeto cifrado en MinIO/S3.
    resp_inactivar = admin_escolar.patch(
        f"{ESTUDIANTES_URL}{est.pk}/",
        {"estado": Estudiante.Estado.INACTIVO},
        format="json",
    )
    assert resp_inactivar.status_code == 200, resp_inactivar.json()
    est.refresh_from_db()
    assert est.estado == Estudiante.Estado.INACTIVO
    assert est.foto_key is None
    assert fake_storage.objetos == {}


# --- Revocación por estudiante aislada ---


def test_revocar_vinculo_de_un_estudiante_no_afecta_al_hermano():
    admin_escolar = _cliente(rol="ADMIN_ESCOLAR", institucion_id=PLANTEL, step_up=True)
    hermano_a = _crear_estudiante(cedula="1710034065", nombres="Ana")
    hermano_b = _crear_estudiante(cedula="1713175071", nombres="Bruno")

    rel_a = RelacionPadreEstudiante.objects.create(
        institucion_id=PLANTEL, padre_perfil_id=PADRE_VALIDO, estudiante=hermano_a, vigente=True
    )
    rel_b = RelacionPadreEstudiante.objects.create(
        institucion_id=PLANTEL, padre_perfil_id=PADRE_VALIDO, estudiante=hermano_b, vigente=True
    )

    resp = admin_escolar.post(f"{RELACIONES_URL}{rel_a.pk}/revocar/")
    assert resp.status_code == 200, resp.json()

    rel_a.refresh_from_db()
    rel_b.refresh_from_db()
    assert rel_a.vigente is False
    assert rel_b.vigente is True


# --- OpenAPI publicado ---


def test_el_contrato_publicado_esta_al_dia():
    publicado = yaml.safe_load(CONTRATO.read_text(encoding="utf-8"))
    generado = SchemaGenerator().get_schema(request=None, public=True)
    assert yaml.safe_load(yaml.safe_dump(generado, allow_unicode=True)) == publicado, (
        "Regenere contracts/openapi-ms-estudiantes.yaml con `manage.py spectacular`."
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
            assert "403" in operacion.get("responses", {}), (metodo, ruta)
