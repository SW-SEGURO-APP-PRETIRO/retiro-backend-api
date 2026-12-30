"""Foto de cédula del padre para la puerta (#119). No amplía la ruta que usa ms-cuidadores."""
import base64

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from identidades import almacen
from identidades.models import MembresiaInstitucion
from shared.fotos_documento import cifrar_foto_documento, descifrar_foto_documento
from tests.conftest import OTRO_PLANTEL, PLANTEL, cedula, crear_membresia, crear_perfil
from tests.test_altas import imagen
from tests.test_api import cliente as cliente_jwt

pytestmark = pytest.mark.django_db

BASE = "/api/v1/identidades/internos/padres/"
PROHIBIDOS = ("telefono", "correo", "email", "foto_documento_key", "usuario_id")


@pytest.fixture
def interno():
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=settings.INTERNAL_SERVICE_TOKEN)
    return api


def url(perfil_id):
    return f"{BASE}{perfil_id}/foto-documento/"


def padre_con_foto(fotos, formato="PNG"):
    cifrado, mime = cifrar_foto_documento(imagen(formato))
    perfil = crear_perfil(
        12, telefono="0991234567", foto_documento_key=f"identidades/padres/12.{formato.lower()}"
    )
    crear_membresia(12, "PADRE")
    fotos.guardar(perfil.foto_documento_key, cifrado)
    return perfil, cifrado, mime


def test_devuelve_png_descifrado_y_nada_mas(interno, fotos, caplog):
    perfil, cifrado, mime = padre_con_foto(fotos)
    caplog.set_level("ERROR")
    respuesta = interno.get(url(perfil.pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 200
    assert respuesta["Cache-Control"] == "no-store" and respuesta["Pragma"] == "no-cache"
    cuerpo = respuesta.json()
    assert set(cuerpo) == {"contenido", "tipo"}
    assert cuerpo["tipo"] == mime == "image/png"
    assert base64.b64decode(cuerpo["contenido"]) == descifrar_foto_documento(cifrado)[0]
    texto = respuesta.content.decode()
    assert "0991234567" not in texto and cedula(12) not in texto and "Ana" not in texto
    assert perfil.foto_documento_key not in texto and "ubicacion-secreta" not in texto
    assert all(clave not in texto for clave in PROHIBIDOS)
    assert perfil.foto_documento_key not in caplog.text and "0991234567" not in caplog.text
    # La ruta del pase titular sigue sin imagen.
    datos = interno.get(f"{BASE}{perfil.pk}/", {"institucion_id": PLANTEL}).json()
    assert "contenido" not in datos and "foto" not in datos


def test_tambien_acepta_jpeg(interno, fotos):
    perfil, cifrado, mime = padre_con_foto(fotos, "JPEG")
    respuesta = interno.get(url(perfil.pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["tipo"] == mime == "image/jpeg"
    assert base64.b64decode(cuerpo["contenido"]) == descifrar_foto_documento(cifrado)[0]


@pytest.mark.parametrize(
    "membresias",
    [
        [],
        [("PADRE", OTRO_PLANTEL, "ACTIVA")],
        [("PADRE", PLANTEL, "INACTIVA")],
        [("PADRE", PLANTEL, "INACTIVA"), ("PADRE", OTRO_PLANTEL, "ACTIVA")],
        [("GUARDIA", PLANTEL, "ACTIVA")],
        [("CUIDADOR_FIJO", PLANTEL, "ACTIVA")],
        [("ADMIN_ESCOLAR", PLANTEL, "ACTIVA")],
    ],
)
def test_quien_no_es_padre_activo_responde_igual_que_uno_inexistente(membresias, interno, fotos):
    perfil, _, _ = padre_con_foto(fotos)
    MembresiaInstitucion.objects.filter(usuario_id=12).delete()
    jornada = {"puerta_id": 1, "hora_inicio": "07:00", "hora_fin": "13:00", "dias_semana": "1,2,3,4,5"}
    for rol, plantel, estado in membresias:
        crear_membresia(12, rol, plantel, estado=estado, **(jornada if rol == "GUARDIA" else {}))
    respuesta = interno.get(url(perfil.pk), {"institucion_id": PLANTEL})
    inexistente = interno.get(url(perfil.pk + 999), {"institucion_id": PLANTEL})
    assert (respuesta.status_code, inexistente.status_code) == (404, 404)
    assert respuesta.json() == inexistente.json()
    assert cedula(12) not in respuesta.content.decode()
    assert perfil.foto_documento_key not in respuesta.content.decode()


def test_sin_plantel_valido_es_400(interno, fotos):
    perfil, _, _ = padre_con_foto(fotos)
    respuesta = interno.get(url(perfil.pk), {})
    assert respuesta.status_code == 400 and list(respuesta.json()) == ["institucion_id"]


@pytest.mark.parametrize("token", [None, "", "otro-token"])
def test_exige_el_token_de_servicio(token, fotos):
    perfil, _, _ = padre_con_foto(fotos)
    api = APIClient()
    if token is not None:
        api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token)
    respuesta = api.get(url(perfil.pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 401
    assert cedula(12) not in respuesta.content.decode()
    assert perfil.foto_documento_key not in respuesta.content.decode()


def test_el_jwt_de_una_persona_no_entrega_la_foto(fotos):
    perfil, _, _ = padre_con_foto(fotos)
    respuesta = cliente_jwt().get(url(perfil.pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 401
    assert cedula(12) not in respuesta.content.decode()


@pytest.mark.parametrize(
    ("caso", "codigo", "detalle"),
    [
        ("vacia", 422, "No se pudo leer la foto del documento."),
        ("corrupta", 422, "No se pudo leer la foto del documento."),
        ("ausente", 422, "No se pudo leer la foto del documento."),
        ("sin_almacen", 503, "El servicio no está disponible. Intente de nuevo."),
    ],
)
def test_si_no_se_puede_leer_no_filtra_secretos(caso, codigo, detalle, interno, fotos, caplog):
    clave = "" if caso == "vacia" else "identidades/padres/12.enc"
    perfil = crear_perfil(12, telefono="0991234567", foto_documento_key=clave)
    crear_membresia(12, "PADRE")
    if caso == "corrupta":
        fotos.guardar(perfil.foto_documento_key, b"no-es-fernet")
    elif caso == "sin_almacen":
        fotos.guardar(perfil.foto_documento_key, b"da-igual")
        almacen.usar(almacen.AlmacenSinConfigurar())
    caplog.set_level("ERROR")
    respuesta = interno.get(url(perfil.pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == codigo
    assert respuesta.json() == {"detalle": detalle}
    texto = respuesta.content.decode()
    assert "0991234567" not in texto and cedula(12) not in texto
    if clave:
        assert clave not in texto and clave not in caplog.text
    assert "0991234567" not in caplog.text and cedula(12) not in caplog.text


def test_una_llave_fernet_invalida_es_422_sin_secretos(interno, fotos, caplog, monkeypatch):
    perfil, _, _ = padre_con_foto(fotos)
    monkeypatch.setattr(settings, "FERNET_KEY", "no-es-una-llave-fernet")
    caplog.set_level("ERROR")
    respuesta = interno.get(url(perfil.pk), {"institucion_id": PLANTEL})
    assert respuesta.status_code == 422
    assert respuesta.json() == {"detalle": "No se pudo leer la foto del documento."}
    texto = respuesta.content.decode() + caplog.text
    assert "no-es-una-llave-fernet" not in texto
    assert perfil.foto_documento_key not in texto
    assert "0991234567" not in texto and cedula(12) not in texto
