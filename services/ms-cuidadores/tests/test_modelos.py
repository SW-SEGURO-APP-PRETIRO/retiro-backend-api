from datetime import date

import pytest
from django.db import IntegrityError, transaction

from cuidadores.models import AutorizacionCuidador, Cuidador, PersonaBloqueada, PropuestaFijo
from tests.conftest import OTRO_PLANTEL, PLANTEL, cedula

pytestmark = pytest.mark.django_db


def cuidador(**extra):
    datos = {"institucion_id": PLANTEL, "tipo": "FIJO", "cedula": cedula(1), "nombres": "Rosa", "apellidos": "Mena"}
    return Cuidador.objects.create(**{**datos, **extra})


def autorizacion(quien, **extra):
    datos = {"institucion_id": PLANTEL, "estudiante_id": 5, "solicitada_por_perfil_id": 10}
    return AutorizacionCuidador.objects.create(cuidador=quien, **{**datos, **extra})


def bloqueada(**extra):
    datos = {"institucion_id": PLANTEL, "estudiante_id": 5, "cedula": cedula(1), "motivo": "x", "registrada_por_id": 1}
    return PersonaBloqueada.objects.create(**{**datos, **extra})


def rechaza(funcion, *args, **kwargs):
    with pytest.raises(IntegrityError), transaction.atomic():
        funcion(*args, **kwargs)


@pytest.mark.parametrize(
    "extra",
    [
        {"tipo": "OTRO"},
        {"cedula": ""},
        {"tipo": "TEMPORAL", "perfil_id": 3},
        {"es_titular": True},
        {"es_titular": True, "perfil_id": 3, "foto_documento_key": "k"},
        {"es_titular": True, "tipo": "TEMPORAL"},
    ],
)
def test_cuidador_invalido(extra):
    rechaza(cuidador, **extra)


def test_tabla_sin_correo_ni_telefono():
    campos = {campo.name for campo in Cuidador._meta.get_fields()}
    assert not campos & {"correo", "email", "telefono", "usuario_id"}


def test_fijo_unico_por_plantel():
    cuidador()
    rechaza(cuidador)
    cuidador(institucion_id=OTRO_PLANTEL)
    cuidador(tipo="TEMPORAL")
    cuidador(tipo="TEMPORAL")
    cuidador(es_titular=True, perfil_id=3)


def test_titular_unico_por_perfil_y_plantel():
    cuidador(es_titular=True, perfil_id=3)
    rechaza(cuidador, es_titular=True, perfil_id=3)
    cuidador(es_titular=True, perfil_id=3, institucion_id=OTRO_PLANTEL)


def test_una_autorizacion_viva_por_cuidador_y_estudiante():
    quien = cuidador()
    primera = autorizacion(quien)
    rechaza(autorizacion, quien, estado="APROBADA")
    autorizacion(quien, estudiante_id=6)
    primera.estado = "REVOCADO"
    primera.save()
    autorizacion(quien)


@pytest.mark.parametrize(
    "extra",
    [
        {"estado": "OTRO"},
        {"fecha_inicio": date(2026, 12, 15)},
        {"fecha_fin": date(2026, 12, 15)},
        {"fecha_inicio": date(2026, 12, 15), "fecha_fin": date(2026, 12, 14)},
    ],
)
def test_autorizacion_invalida(extra):
    rechaza(autorizacion, cuidador(), **extra)


def test_un_bloqueo_activo_por_estudiante_y_cedula():
    primero = bloqueada()
    rechaza(bloqueada)
    bloqueada(estudiante_id=6)
    primero.activa = False
    primero.save()
    bloqueada()


def test_str_no_revela_datos_personales():
    quien = cuidador()
    textos = f"{quien} {autorizacion(quien)} {bloqueada()}"
    assert "Rosa" not in textos and quien.cedula not in textos


def test_health(client):
    respuesta = client.get("/health")
    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok", "servicio": "ms-cuidadores"}


@pytest.mark.parametrize("estado", ["RECHAZADA", "REVOCADA"])
def test_estados_con_los_nombres_de_la_documentacion(estado):
    assert AutorizacionCuidador.Estado.values == ["PENDIENTE", "APROBADA", "RECHAZADO", "REVOCADO", "COMPLETADA"]
    rechaza(autorizacion, cuidador(), estado=estado)


def propuesta(quien, **extra):
    datos = {"solicitada_por_perfil_id": 10, "nombres": "Rosa", "apellidos": "Mena", "correo_huella": "x"}
    return PropuestaFijo.objects.create(cuidador=quien, **{**datos, **extra})


@pytest.mark.parametrize("estado", ["VALIDA", "CONFLICTO"])
def test_una_propuesta_abierta_por_padre_y_estado(estado):
    quien = cuidador()
    propuesta(quien, estado=estado)
    propuesta(quien, estado=estado, solicitada_por_perfil_id=20)
    rechaza(propuesta, quien, estado=estado)


def test_propuesta_con_estado_desconocido_se_rechaza():
    rechaza(propuesta, cuidador(), estado="OTRO")
