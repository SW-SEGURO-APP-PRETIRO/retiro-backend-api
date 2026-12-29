"""#110: consumir_alertas debe respetar `destinos` en la alerta de actividad
sospechosa, para que una alerta leve (p. ej. 3 QR inválidos seguidos) no le
llegue también a ADMIN_SISTEMA cuando el mensaje solo pide avisar a
ADMIN_ESCOLAR. Sin `destinos`, se mantiene el comportamiento anterior: avisar
a ambos roles."""
import asyncio

import pytest
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from core.management.commands.consumir_alertas import _registrar
from core.services import GRUPO_ADMIN_SISTEMA, grupo_admin_escolar

INSTITUCION_ID = 4


def _recibir(canal):
    capa = get_channel_layer()
    return async_to_sync(capa.receive)(canal)


def _recibir_o_nada(canal, espera=0.3):
    capa = get_channel_layer()

    async def _intentar():
        try:
            return await asyncio.wait_for(capa.receive(canal), timeout=espera)
        except asyncio.TimeoutError:
            return None

    return asyncio.run(_intentar())


@pytest.fixture
def grupos_suscritos():
    capa = get_channel_layer()
    canal_sistema, canal_escolar = "canal-sistema", "canal-escolar"
    async_to_sync(capa.group_add)(GRUPO_ADMIN_SISTEMA, canal_sistema)
    async_to_sync(capa.group_add)(grupo_admin_escolar(INSTITUCION_ID), canal_escolar)
    return canal_sistema, canal_escolar


def test_sin_destinos_avisa_a_ambos_roles_como_antes(grupos_suscritos):
    canal_sistema, canal_escolar = grupos_suscritos

    _registrar({
        "institucion_id": INSTITUCION_ID,
        "actor_id": 1,
        "motivo": "3 eventos fallidos",
        "fecha": "2026-12-08T10:00:00+00:00",
    })

    assert _recibir(canal_sistema)["por_usuario"]["*"]["motivo"] == "3 eventos fallidos"
    assert _recibir(canal_escolar)["por_usuario"]["*"]["motivo"] == "3 eventos fallidos"


def test_destinos_solo_admin_escolar_no_avisa_a_admin_sistema(grupos_suscritos):
    canal_sistema, canal_escolar = grupos_suscritos

    _registrar({
        "institucion_id": INSTITUCION_ID,
        "actor_id": None,
        "motivo": "3 códigos QR inválidos o repetidos",
        "fecha": "2027-01-11T17:00:00+00:00",
        "puerta_id": 7,
        "destinos": ["ADMIN_ESCOLAR"],
    })

    assert _recibir(canal_escolar)["por_usuario"]["*"]["puerta_id"] == 7
    assert _recibir_o_nada(canal_sistema) is None


def test_destinos_ambos_roles_avisa_a_los_dos(grupos_suscritos):
    canal_sistema, canal_escolar = grupos_suscritos

    _registrar({
        "institucion_id": INSTITUCION_ID,
        "actor_id": None,
        "motivo": "5 códigos QR inválidos o repetidos",
        "fecha": "2027-01-11T17:05:00+00:00",
        "puerta_id": 7,
        "destinos": ["ADMIN_ESCOLAR", "ADMIN_SISTEMA"],
    })

    assert _recibir(canal_escolar)["por_usuario"]["*"]["puerta_id"] == 7
    assert _recibir(canal_sistema)["por_usuario"]["*"]["puerta_id"] == 7


def test_la_alerta_en_vivo_incluye_puerta_id(grupos_suscritos):
    canal_sistema, _ = grupos_suscritos

    _registrar({
        "institucion_id": INSTITUCION_ID,
        "actor_id": 9,
        "motivo": "x",
        "fecha": "2026-12-08T10:00:00+00:00",
        "puerta_id": 3,
    })

    assert _recibir(canal_sistema)["por_usuario"]["*"]["puerta_id"] == 3
