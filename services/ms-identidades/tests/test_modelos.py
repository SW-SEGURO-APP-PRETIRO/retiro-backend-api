from datetime import time

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from identidades.models import DIAS_VALIDOS, MembresiaInstitucion, PerfilPersona
from tests.conftest import cedula, crear_membresia, crear_perfil

pytestmark = pytest.mark.django_db

JORNADA = {"puerta_id": 3, "hora_inicio": time(7), "hora_fin": time(14), "dias_semana": "1,2,3,4,5"}


def test_columnas_del_modelo_aprobado():
    def columnas(modelo):
        return {campo.name for campo in modelo._meta.get_fields()}

    assert columnas(PerfilPersona) == {
        "id", "usuario_id", "cedula", "nombres", "apellidos", "telefono", "foto_documento_key", "actualizado_en",
    }
    assert columnas(MembresiaInstitucion) == {
        "id", "usuario_id", "institucion_id", "rol", "puerta_id", "hora_inicio", "hora_fin", "dias_semana",
        "estado", "asignada_en",
    }


def test_cedula_obligatoria_en_la_base():
    with pytest.raises(IntegrityError):
        crear_perfil(1, cedula="")


def test_cedula_unica():
    crear_perfil(1, cedula=cedula(1))
    with pytest.raises(IntegrityError):
        crear_perfil(2, cedula=cedula(1))


@pytest.mark.parametrize("valor", ["", "123", "1700000000", "9912345678", "17000000a1", "²²²²²²²²²²"])
def test_cedula_invalida(valor):
    perfil = PerfilPersona(usuario_id=1, cedula=valor, nombres="Ana", apellidos="Pérez")
    with pytest.raises(ValidationError) as error:
        perfil.full_clean()
    assert "cedula" in error.value.message_dict


def test_cedula_valida():
    PerfilPersona(usuario_id=1, cedula=cedula(1), nombres="Ana", apellidos="Pérez").full_clean()


def test_admin_sistema_no_puede_tener_membresia_ni_directo_en_la_base():
    with pytest.raises(IntegrityError):
        crear_membresia(1, "ADMIN_SISTEMA")


@pytest.mark.parametrize("campo", ["puerta_id", "hora_inicio", "hora_fin", "dias_semana"])
def test_la_base_rechaza_guardia_con_jornada_incompleta(campo):
    vacio = "" if campo == "dias_semana" else None
    with pytest.raises(IntegrityError):
        crear_membresia(1, "GUARDIA", **{**JORNADA, campo: vacio})


def test_la_base_rechaza_jornada_en_otro_rol():
    with pytest.raises(IntegrityError):
        crear_membresia(1, "PADRE", **JORNADA)


def test_la_base_acepta_guardia_completo():
    assert crear_membresia(1, "GUARDIA", **JORNADA).pk


def test_textos_sin_datos_personales():
    assert str(crear_perfil(1)).startswith("Perfil ")
    assert "Ana" not in str(PerfilPersona.objects.get())


def test_dias_validos():
    assert len(DIAS_VALIDOS) == 127
    assert {"1", "7", "1,2,3,4,5", "1,2,3,4,5,6,7"} <= set(DIAS_VALIDOS)


@pytest.mark.parametrize("dias", ["0", "8", "1,8", "2,1", "1,1", "1,2,", " 1", "a", "1;2"])
def test_la_base_rechaza_dias_fuera_de_rango_o_desordenados(dias):
    with pytest.raises(IntegrityError):
        crear_membresia(20, "GUARDIA", puerta_id=3, hora_inicio=time(7), hora_fin=time(14), dias_semana=dias)


def test_la_base_acepta_dias_validos():
    crear_membresia(20, "GUARDIA", puerta_id=3, hora_inicio=time(7), hora_fin=time(14), dias_semana="1,3,5")
