"""Pruebas síncronas de core/services.py (HU-25, HU-26): creación, emisión y
marcado de notificaciones, sin necesidad de un servidor Channels real."""
import pytest

from core.models import Notificacion
from core.services import (
    crear_y_emitir_notificacion,
    marcar_leida,
    marcar_todas_leidas,
    notificaciones_de,
)

pytestmark = pytest.mark.django_db


def test_crear_y_emitir_notificacion_crea_una_fila_por_destinatario():
    creadas = crear_y_emitir_notificacion(
        destinatario_ids=[1, 2],
        institucion_id=4,
        tipo="retiro.confirmado",
        titulo="Retiro confirmado",
        mensaje="Tu hijo fue retirado.",
        referencia="retiro:1",
    )
    assert len(creadas) == 2
    assert Notificacion.objects.filter(destinatario_id=1).exists()
    assert Notificacion.objects.filter(destinatario_id=2).exists()
    assert all(n.institucion_id == 4 and not n.leida for n in creadas)


def test_crear_notificacion_sanitiza_titulo_y_mensaje():
    """"Cuerpo sanitizado" del documento de arquitectura + RS-23 (XSS)."""
    [n] = crear_y_emitir_notificacion(
        destinatario_ids=1,
        institucion_id=0,
        tipo="x",
        titulo="<b>Retiro</b>",
        mensaje="<img src=x onerror=alert(1)>Tu hijo fue retirado.",
    )
    assert n.titulo == "Retiro"
    assert "<img" not in n.mensaje
    assert n.mensaje == "Tu hijo fue retirado."


def test_crear_y_emitir_notificacion_acepta_un_solo_id():
    creadas = crear_y_emitir_notificacion(
        destinatario_ids=5, institucion_id=0, tipo="x", titulo="t", mensaje="m",
    )
    assert len(creadas) == 1
    assert creadas[0].destinatario_id == 5


def test_crear_y_emitir_notificacion_sin_duplicar_destinatarios_repetidos():
    creadas = crear_y_emitir_notificacion(
        destinatario_ids=[1, 1, 1], institucion_id=0, tipo="x", titulo="t", mensaje="m",
    )
    assert len(creadas) == 1


def test_mismo_event_id_no_duplica_el_aviso_del_mismo_destinatario():
    """#44: un reintento/reentrega de RabbitMQ con el mismo event_id no debe
    crear un segundo aviso (ni reenviarlo) para un destinatario que ya lo tenía."""
    primera = crear_y_emitir_notificacion(
        destinatario_ids=[1, 2],
        institucion_id=4,
        tipo="retiro.confirmado",
        titulo="Retiro confirmado",
        mensaje="Tu hijo fue retirado.",
        event_id="evento-1",
    )
    assert len(primera) == 2

    segunda = crear_y_emitir_notificacion(
        destinatario_ids=[1, 2],
        institucion_id=4,
        tipo="retiro.confirmado",
        titulo="Retiro confirmado",
        mensaje="Tu hijo fue retirado.",
        event_id="evento-1",
    )
    assert segunda == []
    assert Notificacion.objects.filter(event_id="evento-1").count() == 2


def test_mismo_event_id_con_un_destinatario_nuevo_solo_crea_el_que_falta():
    crear_y_emitir_notificacion(
        destinatario_ids=[1], institucion_id=0, tipo="x", titulo="t", mensaje="m", event_id="evento-2"
    )

    creadas = crear_y_emitir_notificacion(
        destinatario_ids=[1, 2], institucion_id=0, tipo="x", titulo="t", mensaje="m", event_id="evento-2"
    )

    assert [n.destinatario_id for n in creadas] == [2]
    assert Notificacion.objects.filter(event_id="evento-2").count() == 2


def test_sin_event_id_no_se_deduplica_nunca():
    """Sin event_id (mensaje antiguo o publicado sin el helper versionado) no hay
    forma de saber que es repetido, así que se crea igual (igual que en
    consumir_auditoria)."""
    crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    creadas = crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")

    assert len(creadas) == 1
    assert Notificacion.objects.filter(destinatario_id=1).count() == 2


def test_notificaciones_de_filtra_por_destinatario():
    crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    crear_y_emitir_notificacion(destinatario_ids=2, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    assert notificaciones_de(1).count() == 1
    assert notificaciones_de(2).count() == 1


def test_marcar_leida_actualiza_leida_y_leida_en():
    [n] = crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    actualizada = marcar_leida(1, n.pk)
    assert actualizada.leida is True
    assert actualizada.leida_en is not None


def test_marcar_leida_de_otro_usuario_no_hace_nada():
    [n] = crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    assert marcar_leida(999, n.pk) is None
    n.refresh_from_db()
    assert n.leida is False


def test_marcar_todas_leidas_solo_afecta_al_usuario_y_a_las_no_leidas():
    crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    crear_y_emitir_notificacion(destinatario_ids=1, institucion_id=0, tipo="x", titulo="t", mensaje="m")
    crear_y_emitir_notificacion(destinatario_ids=2, institucion_id=0, tipo="x", titulo="t", mensaje="m")

    actualizadas = marcar_todas_leidas(1)

    assert actualizadas == 2
    assert notificaciones_de(1).filter(leida=False).count() == 0
    assert notificaciones_de(2).filter(leida=False).count() == 1
