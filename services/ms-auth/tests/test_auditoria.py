"""Qué queda en el log y en la bitácora, y qué no debe quedar nunca."""
import logging

import pytest
from django.db import transaction
from django.test import RequestFactory

from cuentas import auditoria, services
from cuentas.errores import ServicioNoDisponible
from shared import event_bus
from shared.registro import LOGGING
from tests.conftest import CLAVE, CORREO, NUEVA
from tests.test_enrolamiento_y_recuperacion import confirmar, pedir


def resumen(eventos) -> list[tuple]:
    return [(e["tipo"], e["resultado"], e["detalle"]["motivo"]) for e in eventos]


def test_un_ingreso_se_anota_como_tecnico_y_global(cuenta, ingresar, eventos, caplog):
    caplog.set_level(logging.INFO)
    usuario, codigo = cuenta()
    ingresar(codigo())
    assert eventos == [
        {
            "institucion_id": 0, "categoria": "TECNICA", "tipo": "auth.login", "actor_id": usuario.pk,
            "ip_origen": "127.0.0.1", "resultado": "EXITO", "detalle": {"usuario_id": usuario.pk, "motivo": "sesion"},
        }
    ]
    assert f"auth.login resultado=EXITO cuenta={usuario.pk} motivo=sesion ip=127.0.0.1" in caplog.text


def test_cada_fallo_deja_su_motivo(cuenta, ingresar, eventos):
    _, codigo = cuenta()
    cuenta(email="pendiente@example.com", estado="PENDIENTE", enrolada=False)
    ingresar(correo="nadie@example.com")
    ingresar(correo="pendiente@example.com")
    for clave in ("incorrecta", CLAVE, "incorrecta", CLAVE):
        ingresar(clave=clave)
    assert resumen(eventos) == [
        ("auth.login", "FALLO", "cuenta_inexistente"),
        ("auth.login", "FALLO", "cuenta_pendiente"),
        ("auth.login", "FALLO", "ingreso"),
        ("auth.totp_invalido", "FALLO", "ingreso"),
        ("auth.login", "FALLO", "ingreso"),
        ("auth.bloqueo", "EXITO", "ingreso"),
        ("auth.login", "FALLO", "bloqueo_temporal"),
    ]


def test_sesion_bloqueo_y_recuperacion(cuenta, ingresar, enviar, eventos, reloj, monkeypatch):
    monkeypatch.setattr(event_bus, "publicar", lambda *a: None)
    usuario, codigo = cuenta()
    tokens = ingresar(codigo()).json()["datos"]
    reloj.avanzar(30)
    enviar("reautenticar", access=tokens["access"], contrasena="incorrecta", codigo_totp=codigo())
    enviar("reautenticar", access=tokens["access"], contrasena=CLAVE, codigo_totp=codigo())
    enviar("cerrar-sesion", access=tokens["access"], refresh=tokens["refresh"])
    confirmar(enviar, pedir(enviar), NUEVA)
    pedir(enviar, "nadie@example.com")
    services.bloquear_cuenta(usuario.pk, actor_id=1)
    assert resumen(eventos)[1:] == [
        ("auth.reautenticacion", "FALLO", "reautenticacion"),
        ("auth.reautenticacion", "EXITO", ""),
        ("auth.cierre_sesion", "EXITO", ""),
        ("auth.recuperacion", "EXITO", "enlace_enviado"),
        ("auth.recuperacion", "EXITO", "clave_reemplazada"),
        ("auth.recuperacion", "FALLO", "sin_cuenta_activa"),
        ("cuenta.bloqueada", "EXITO", ""),
    ]
    assert (eventos[-1]["actor_id"], eventos[-1]["detalle"]["usuario_id"]) == (1, usuario.pk)


def test_nunca_se_escribe_un_secreto_ni_el_correo(cuenta, ingresar, enviar, eventos, reloj, caplog):
    caplog.set_level(logging.DEBUG)
    _, codigo = cuenta()
    usado = codigo()
    tokens = ingresar(usado).json()["datos"]
    ingresar(usado, clave="secreta-mala")
    ingresar(correo="nadie@example.com")
    enviar("refresh", refresh=tokens["refresh"])
    enviar("refresh", refresh="token-malo")
    enlace = pedir(enviar)
    confirmar(enviar, enlace, NUEVA)
    escrito = caplog.text + str(eventos)
    secretos = (CORREO, "nadie@example.com", CLAVE, NUEVA, "secreta-mala", "token-malo", enlace, *tokens.values())
    assert [s for s in secretos if isinstance(s, str) and s in escrito] == []
    assert usado not in str(eventos)


def test_lo_que_se_deshace_no_se_anota(db, monkeypatch, eventos, django_capture_on_commit_callbacks):
    monkeypatch.undo()
    monkeypatch.setattr(auditoria, "en_segundo_plano", eventos.append)
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(ServicioNoDisponible), transaction.atomic():
            auditoria.anotar("auth.login", 1)
            raise ServicioNoDisponible
        assert eventos == []
        auditoria.anotar("auth.login", 2)
    assert [e["actor_id"] for e in eventos] == [2]


def test_un_503_dice_la_causa_en_el_log(cuenta, ingresar, redis_falso, monkeypatch, caplog):
    import redis

    _, codigo = cuenta()

    def caido(*args, **opciones):
        raise redis.TimeoutError("detalle que no debe salir")

    monkeypatch.setattr(redis_falso, "hgetall", caido)
    assert ingresar(codigo()).status_code == 503
    assert "POST /api/v1/auth/ingresar/ respondió 503 SERVICIO_NO_DISPONIBLE causa=TimeoutError" in caplog.text
    assert "detalle que no debe salir" not in "".join(
        r.getMessage() for r in caplog.records if r.name == "cuentas.errores"
    )


@pytest.mark.parametrize(
    ("cabecera", "esperada"),
    [("190.12.3.4, 10.0.0.1", "190.12.3.4"), ("2001:db8::1", "2001:db8::1"), ("no:es:una:ip", None), ("<script>", None)],
)
def test_solo_se_guarda_una_ip_valida(cabecera, esperada):
    vistas = []
    auditoria.IpOrigen(lambda r: vistas.append(auditoria._ip.get()))(
        RequestFactory().get("/", HTTP_X_FORWARDED_FOR=cabecera)
    )
    assert vistas == [esperada] and auditoria._ip.get() is None


def test_los_errores_de_django_salen_por_la_consola(settings):
    assert settings.LOGGING is LOGGING
    assert LOGGING["loggers"]["django"]["handlers"] == LOGGING["root"]["handlers"] == ["consola"]
