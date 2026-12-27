"""Pruebas de la bitácora inmutable (RS-19, RS-20, RS-21).

Cubre: la cadena de hash se rompe si se altera un evento (capa 3), y las
escrituras simultáneas no bifurcan la secuencia (capa de transacción) y
que los triggers de BD rechazan UPDATE/DELETE directos (capa 2).
"""
import pytest
from django.db import connection

from core.management.commands.consumir_auditoria import _registrar
from core.models import EventoAuditoria
from core.verificacion import verificar_cadena

pytestmark = pytest.mark.django_db


def test_dos_eventos_se_encadenan_correctamente():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})
    _registrar({"institucion_id": 1, "tipo": "retiro.confirmado", "actor_id": 10, "resultado": "EXITO"})

    eventos = list(EventoAuditoria.objects.filter(institucion_id=1).order_by("secuencia"))
    assert [e.secuencia for e in eventos] == [1, 2]
    assert eventos[1].hash_anterior == eventos[0].hash_propio

    valida, motivo = verificar_cadena(1)
    assert valida, motivo


def test_escrituras_de_distintas_instituciones_no_se_mezclan():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})
    _registrar({"institucion_id": 2, "tipo": "usuario.login", "actor_id": 20, "resultado": "EXITO"})
    _registrar({"institucion_id": 1, "tipo": "retiro.confirmado", "actor_id": 10, "resultado": "EXITO"})

    secuencias_inst_1 = list(
        EventoAuditoria.objects.filter(institucion_id=1).order_by("secuencia").values_list("secuencia", flat=True)
    )
    secuencias_inst_2 = list(
        EventoAuditoria.objects.filter(institucion_id=2).order_by("secuencia").values_list("secuencia", flat=True)
    )
    # Cada institución tiene su propia cadena: no se "roban" números de secuencia entre sí.
    assert secuencias_inst_1 == [1, 2]
    assert secuencias_inst_2 == [1]


def test_cadena_se_rompe_si_se_altera_un_evento():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})
    _registrar({"institucion_id": 1, "tipo": "retiro.confirmado", "actor_id": 10, "resultado": "EXITO"})

    valida_antes, _ = verificar_cadena(1)
    assert valida_antes

    # Simula una alteración directa en la BD (sin pasar por Django), quitando primero
    # el trigger que normalmente la bloquearía, para comprobar que la capa 3 (hash) la detecta.
    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER trg_auditoria_no_update")
        cursor.execute(
            "UPDATE core_eventoauditoria SET detalle = '{\"alterado\": true}' WHERE secuencia = 1 AND institucion_id = 1"
        )

    valida_despues, motivo = verificar_cadena(1)
    assert not valida_despues
    assert "hash_propio no coincide" in motivo


def test_hash_incluye_categoria_resultado_e_ip_origen():
    """BE-4.1: la preimagen del hash es institucion_id, secuencia, fecha, actor,
    categoria, tipo, resultado, IP, detalle y hash_anterior — alterar cualquiera de
    los 3 campos que antes no entraban al hash (categoria, resultado, ip_origen)
    también debe romper la cadena."""
    _registrar(
        {
            "institucion_id": 1,
            "tipo": "usuario.login",
            "actor_id": 10,
            "categoria": "OPERATIVA",
            "resultado": "EXITO",
            "ip_origen": "10.0.0.1",
        }
    )

    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER trg_auditoria_no_update")
        cursor.execute(
            "UPDATE core_eventoauditoria SET categoria = 'TECNICA' WHERE secuencia = 1 AND institucion_id = 1"
        )

    valida, motivo = verificar_cadena(1)
    assert not valida
    assert "hash_propio no coincide" in motivo


def test_trigger_rechaza_update_directo():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})

    with pytest.raises(Exception, match="inmutable"):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE core_eventoauditoria SET tipo = 'hackeado' WHERE secuencia = 1")


def test_trigger_rechaza_delete_directo():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})

    with pytest.raises(Exception, match="inmutable"):
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM core_eventoauditoria WHERE secuencia = 1")


def test_modelo_rechaza_guardar_un_evento_existente():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})
    evento = EventoAuditoria.objects.get(institucion_id=1, secuencia=1)

    with pytest.raises(Exception, match="inmutable"):
        evento.tipo = "hackeado"
        evento.save()


def test_modelo_rechaza_delete_de_un_evento():
    _registrar({"institucion_id": 1, "tipo": "usuario.login", "actor_id": 10, "resultado": "EXITO"})
    evento = EventoAuditoria.objects.get(institucion_id=1, secuencia=1)

    with pytest.raises(Exception, match="inmutable"):
        evento.delete()
