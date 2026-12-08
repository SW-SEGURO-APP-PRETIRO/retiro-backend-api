"""Push de FCM (HU-25): además del WebSocket, cada notificación intenta un push a
los dispositivos registrados. Sin FCM_CREDENTIALS_PATH (no existe el proyecto de
Firebase todavía), no debe romper nada — solo no envía nada (ver core/fcm.py)."""
import pytest

from core.models import DispositivoFCM
from core.services import (
    crear_y_emitir_notificacion,
    eliminar_dispositivo_fcm,
    registrar_dispositivo_fcm,
)

pytestmark = pytest.mark.django_db


def test_registrar_dispositivo_crea_y_actualiza():
    registrar_dispositivo_fcm(1, "token-a")
    assert DispositivoFCM.objects.filter(usuario_id=1, token="token-a").exists()

    registrar_dispositivo_fcm(1, "token-a")  # reemplazar el mismo token: no duplica
    assert DispositivoFCM.objects.filter(token="token-a").count() == 1


def test_registrar_el_mismo_token_para_otro_usuario_se_lo_quita_al_anterior():
    registrar_dispositivo_fcm(1, "token-compartido")
    registrar_dispositivo_fcm(2, "token-compartido")

    assert not DispositivoFCM.objects.filter(usuario_id=1).exists()
    assert DispositivoFCM.objects.get(token="token-compartido").usuario_id == 2


def test_eliminar_dispositivo_solo_borra_el_propio():
    registrar_dispositivo_fcm(1, "token-a")
    borrados = eliminar_dispositivo_fcm(2, "token-a")
    assert borrados == 0
    assert DispositivoFCM.objects.filter(token="token-a").exists()

    borrados = eliminar_dispositivo_fcm(1, "token-a")
    assert borrados == 1
    assert not DispositivoFCM.objects.filter(token="token-a").exists()


def test_crear_notificacion_sin_dispositivo_registrado_no_intenta_nada(monkeypatch):
    llamadas = []
    monkeypatch.setattr("core.fcm.enviar_push", lambda *a, **k: llamadas.append(a))
    crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    assert llamadas == []


def test_crear_notificacion_con_dispositivo_registrado_llama_a_enviar_push(monkeypatch):
    registrar_dispositivo_fcm(1, "token-a")
    llamadas = []
    monkeypatch.setattr("core.fcm.enviar_push", lambda token, titulo, cuerpo, data=None: llamadas.append((token, titulo, cuerpo, data)))

    crear_y_emitir_notificacion(
        destinatario_ids=1, institucion_id=0, tipo="retiro.confirmado", titulo="Retiro confirmado", mensaje="Tu hijo fue retirado.",
    )

    assert len(llamadas) == 1
    token, titulo, cuerpo, data = llamadas[0]
    assert token == "token-a"
    assert titulo == "Retiro confirmado"
    assert data["tipo"] == "retiro.confirmado"


def test_sin_fcm_credentials_path_no_rompe_la_notificacion():
    """Sin el proyecto de Firebase creado todavía: no debe lanzar ninguna excepción."""
    registrar_dispositivo_fcm(1, "token-a")
    creadas = crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    assert len(creadas) == 1  # la notificación queda guardada aunque no haya push real
