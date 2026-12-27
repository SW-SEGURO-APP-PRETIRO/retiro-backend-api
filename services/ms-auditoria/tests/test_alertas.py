"""Pruebas de HU-36: alertas ante actividad sospechosa.

"Como Administrador del Sistema quiero recibir alertas ante actividad
sospechosa para reaccionar rápido." Regla implementada: 3 eventos FALLO del
mismo actor, en la misma institución, dentro de 5 minutos.
"""
import pytest
from django.db import connection

from core import verificacion
from core.management.commands import consumir_auditoria
from core.management.commands.consumir_auditoria import COLA_ALERTAS, _registrar
from core.verificacion import verificar_cadena_y_alertar

pytestmark = pytest.mark.django_db


@pytest.fixture
def publicar_falso(monkeypatch):
    llamadas = []
    monkeypatch.setattr(consumir_auditoria, "publicar", lambda cola, evento: llamadas.append((cola, evento)))
    return llamadas


@pytest.fixture
def publicar_falso_verificacion(monkeypatch):
    llamadas = []
    monkeypatch.setattr(verificacion, "publicar", lambda cola, evento: llamadas.append((cola, evento)))
    return llamadas


def test_verificar_cadena_y_alertar_no_publica_si_la_cadena_es_valida(publicar_falso_verificacion):
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})

    valida, motivo = verificar_cadena_y_alertar(1)

    assert valida
    assert motivo is None
    assert publicar_falso_verificacion == []


def test_verificar_cadena_y_alertar_publica_alerta_si_la_cadena_esta_rota(publicar_falso_verificacion):
    """BE-4.1: si la cadena no verifica, se publica una alerta de actividad sospechosa."""
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})

    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER trg_auditoria_no_update")
        cursor.execute(
            "UPDATE core_eventoauditoria SET detalle = '{\"alterado\": true}' WHERE secuencia = 1 AND institucion_id = 1"
        )

    valida, motivo = verificar_cadena_y_alertar(1)

    assert not valida
    assert motivo is not None
    assert len(publicar_falso_verificacion) == 1
    cola, evento = publicar_falso_verificacion[0]
    assert cola == COLA_ALERTAS
    assert evento["institucion_id"] == 1


def test_alerta_se_dispara_al_tercer_fallo_del_mismo_actor(publicar_falso):
    for _ in range(2):
        _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "FALLO"})
    assert publicar_falso == []  # con 1 y 2 fallos, todavía no alerta

    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "FALLO"})

    assert len(publicar_falso) == 1
    cola, evento = publicar_falso[0]
    assert cola == COLA_ALERTAS
    assert evento["institucion_id"] == 1
    assert evento["actor_id"] == 10


def test_alerta_no_se_repite_en_cada_fallo_subsiguiente(publicar_falso):
    for _ in range(5):
        _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "FALLO"})

    # Se dispara justo al llegar al umbral (el 3er fallo), no de nuevo en el 4to ni el 5to.
    assert len(publicar_falso) == 1


def test_eventos_exito_no_cuentan_para_la_alerta(publicar_falso):
    # Solo 2 FALLO (los EXITO intercalados no suman al contador) -> no llega al umbral de 3.
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "FALLO"})
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "FALLO"})

    assert publicar_falso == []


def test_fallos_de_actores_distintos_no_se_mezclan(publicar_falso):
    for actor_id in (10, 20, 30):
        _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": actor_id, "resultado": "FALLO"})

    assert publicar_falso == []  # 1 fallo por actor, ninguno llega al umbral de 3


def test_evento_sin_actor_no_rompe_nada(publicar_falso):
    _registrar({"institucion_id": 1, "tipo": "sistema.arranque", "actor_id": None, "resultado": "FALLO"})
    assert publicar_falso == []
