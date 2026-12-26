import re

import pyotp
import pytest
import redis
from django.core import mail

from cuentas.models import TokenRecuperacion
from tests.conftest import CLAVE, CORREO, NUEVA


def error(respuesta) -> str:
    assert respuesta.status_code == 400, respuesta.json()
    return respuesta.json()["error"]["codigo"]


def codigo_de(secreto, reloj):
    return pyotp.TOTP(secreto).generate_otp(int(reloj.ahora) // 30)


# --- Clave temporal y enrolamiento ---


def test_clave_temporal_obliga_a_cambiarla_y_a_enrolar(cuenta, ingresar, enviar, reloj):
    usuario, _ = cuenta(enrolada=False, temporal=True)
    datos = ingresar().json()["datos"]
    assert (datos["requiere_cambio_contrasena"], datos["requiere_enrolamiento"]) == (True, True)
    assert set(datos) == {"requiere_cambio_contrasena", "requiere_enrolamiento", "ticket"}
    ticket = datos["ticket"]
    assert error(enviar("enrolar-totp", ticket=ticket)) == "TICKET_INVALIDO"
    # `enrolar-totp` gasta cualquier ticket que reciba: hay que ingresar otra vez.
    ticket = ingresar().json()["datos"]["ticket"]

    def cambiar(**cambios):
        cuerpo = {"ticket": ticket, "contrasena_actual": CLAVE, "nueva_contrasena": NUEVA, **cambios}
        return enviar("cambiar-contrasena-temporal", **cuerpo)

    assert error(cambiar(contrasena_actual="incorrecta")) == "CONTRASENA_ACTUAL_INVALIDA"
    for mala in ("corta", "x" * 65, "password1234", "rosa y sus gatos", "viva el montebello", CLAVE):
        assert error(cambiar(nueva_contrasena=mala)) == "POLITICA_CONTRASENA"
    enrolado = cambiar()
    assert enrolado.status_code == 200, enrolado.json()
    assert error(cambiar()) == "TICKET_INVALIDO"

    datos = enrolado.json()["datos"]
    usuario.refresh_from_db()
    assert not usuario.totp_activo and datos["secreto_totp"] not in usuario.totp_secreto_cifrado
    confirmar = {"ticket": datos["ticket_confirmacion"]}
    bueno = codigo_de(datos["secreto_totp"], reloj)
    malo = "000000" if bueno != "000000" else "111111"
    assert error(enviar("confirmar-enrolamiento", **confirmar, codigo_totp=malo)) == "CODIGO_TOTP_INVALIDO"
    assert enviar("confirmar-enrolamiento", **confirmar, codigo_totp=bueno).status_code == 200
    assert error(enviar("confirmar-enrolamiento", **confirmar, codigo_totp=bueno)) == "TICKET_INVALIDO"
    # El código de la confirmación tampoco se puede repetir al ingresar.
    assert ingresar(bueno, clave=NUEVA).status_code == 401
    reloj.avanzar(30)
    assert ingresar(codigo_de(datos["secreto_totp"], reloj), clave=NUEVA).status_code == 200


def test_el_primer_administrador_solo_enrola(cuenta, ingresar, enviar):
    cuenta(enrolada=False)
    datos = ingresar().json()["datos"]
    assert (datos["requiere_cambio_contrasena"], datos["requiere_enrolamiento"]) == (False, True)
    enrolado = enviar("enrolar-totp", ticket=datos["ticket"])
    assert enrolado.status_code == 200 and set(enrolado.json()["datos"]) == {"secreto_totp", "ticket_confirmacion"}
    assert error(enviar("enrolar-totp", ticket=datos["ticket"])) == "TICKET_INVALIDO"
    # Sin confirmar, el ingreso vuelve a pedir enrolamiento.
    assert ingresar().json()["datos"]["requiere_enrolamiento"] is True


def test_la_clave_temporal_vence_a_las_72_horas(cuenta, ingresar, reloj):
    cuenta(enrolada=False, temporal=True)
    reloj.avanzar(72 * 3600 - 1)
    assert ingresar().status_code == 200
    reloj.avanzar(1)
    assert ingresar().status_code == 401


def test_el_ticket_vence_a_los_15_minutos(cuenta, ingresar, enviar, reloj):
    cuenta(enrolada=False)
    ticket = ingresar().json()["datos"]["ticket"]
    reloj.avanzar(900)
    assert error(enviar("enrolar-totp", ticket=ticket)) == "TICKET_INVALIDO"


# --- 25. Recuperación ---


def pedir(enviar, correo=CORREO) -> str | None:
    mail.outbox.clear()
    respuesta = enviar("solicitar-recuperacion", correo=correo)
    assert respuesta.status_code == 200 and respuesta.json()["datos"] == {}
    return re.search(r"#token=(\S+)", mail.outbox[0].body)[1] if mail.outbox else None


def confirmar(enviar, token, clave=NUEVA):
    return enviar("confirmar-recuperacion", token=token, nueva_contrasena=clave)


def test_recuperar_cambia_la_clave_y_sigue_exigiendo_totp(cuenta, ingresar, enviar):
    _, codigo = cuenta()
    token = pedir(enviar)
    assert mail.outbox[0].to == [CORREO]
    assert not TokenRecuperacion.objects.filter(hash_token=token).exists()
    assert error(confirmar(enviar, token, "corta")) == "POLITICA_CONTRASENA"
    assert confirmar(enviar, token).status_code == 200
    assert error(confirmar(enviar, token)) == "TOKEN_INVALIDO"
    assert ingresar(clave=NUEVA).status_code == 401
    assert ingresar(codigo(), clave=NUEVA).status_code == 200


def test_la_respuesta_es_la_misma_si_el_correo_no_existe(cuenta, enviar):
    cuenta()
    cuenta(email="pendiente@example.com", estado="PENDIENTE")
    respuestas = [enviar("solicitar-recuperacion", correo=c) for c in (CORREO, "nadie@example.com", "pendiente@example.com")]
    assert len({(r.status_code, r.content) for r in respuestas}) == 1
    assert [m.to for m in mail.outbox] == [[CORREO]]


def test_el_token_vence_y_solo_vale_el_ultimo(cuenta, enviar, reloj):
    cuenta()
    primero, segundo = pedir(enviar), pedir(enviar)
    assert error(confirmar(enviar, primero)) == "TOKEN_INVALIDO"
    reloj.avanzar(900)
    # Un token inválido no revela además si la clave cumple la política.
    assert error(confirmar(enviar, segundo, "corta")) == "TOKEN_INVALIDO"
    assert error(confirmar(enviar, "inventado")) == "TOKEN_INVALIDO"


def test_no_se_puede_inundar_de_correos(cuenta, enviar, reloj):
    cuenta()
    assert [bool(pedir(enviar)) for _ in range(4)] == [True, True, True, False]
    reloj.avanzar(901)
    assert pedir(enviar)


@pytest.mark.parametrize("cuerpo", [{}, {"token": 5, "nueva_contrasena": NUEVA}, {"token": "x", "nueva_contrasena": NUEVA, "usuario_id": 1}])
def test_un_cuerpo_mal_formado_responde_solicitud_invalida(cuerpo, enviar):
    assert error(enviar("confirmar-recuperacion", **cuerpo)) == "SOLICITUD_INVALIDA"


def test_si_redis_no_responde_da_503(cuenta, ingresar, enviar, redis_falso, monkeypatch):
    cuenta(enrolada=False)
    ticket = ingresar().json()["datos"]["ticket"]

    def caido(*args, **opciones):
        raise redis.TimeoutError

    for orden in ("set", "get", "getdel"):
        monkeypatch.setattr(redis_falso, orden, caido, raising=False)
    assert ingresar().status_code == 503
    assert enviar("enrolar-totp", ticket=ticket).status_code == 503
    assert enviar("confirmar-enrolamiento", ticket=ticket, codigo_totp="123456").status_code == 503
