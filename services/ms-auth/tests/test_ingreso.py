"""Ingreso, bloqueo y TOTP. Los números son los de notes/seguridad/ataques-qr-y-auth.md."""
import jwt
import pytest
from django.conf import settings

from cuentas import services
from cuentas.errores import ServicioNoDisponible
from cuentas.models import Usuario
from shared.jwt_auth import validar_access
from tests.conftest import CLAVE, CORREO

FALLO = {"error": {"codigo": "AUTENTICACION_FALLIDA", "mensaje": "No se pudo iniciar sesión.", "detalles": {}}}


def falla(respuesta) -> bool:
    return respuesta.status_code == 401 and respuesta.json() == FALLO


def test_ingreso_devuelve_tokens_segun_el_contrato(cuenta, ingresar):
    usuario, codigo = cuenta()
    respuesta = ingresar(codigo(), correo="  ROSA@Example.com ")
    assert respuesta.status_code == 200, respuesta.json()
    assert respuesta["Cache-Control"] == "no-store"
    datos = respuesta.json()["datos"]
    assert set(datos) == {"access", "refresh", "expira_en"} and datos["expira_en"] == 900
    access, refresh = (
        jwt.decode(datos[t], settings.JWT_PUBLIC_KEY, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
        for t in ("access", "refresh")
    )
    validar_access(access)
    assert access["exp"] - access["iat"] == 900 and refresh["exp"] - refresh["iat"] == 604800
    assert (refresh["token_type"], refresh["step_up"], access["jti"] != refresh["jti"]) == ("refresh", False, True)
    esperado = {"sub": str(usuario.pk), "perfil_id": "45", "rol": "PADRE", "institucion_id": 7}
    assert all(token[k] == v for token in (access, refresh) for k, v in esperado.items())


def test_las_claves_se_guardan_con_argon2id(cuenta):
    partes = cuenta()[0].password_hash.split("$")
    memoria, vueltas, hilos = (int(p.split("=")[1]) for p in partes[3].split(","))
    assert partes[1] == "argon2id" and memoria >= 19456 and vueltas >= 2 and hilos >= 1


# --- 22. Fuerza bruta de clave ---


def test_tres_fallos_bloquean_quince_minutos(cuenta, ingresar, reloj):
    _, codigo = cuenta()
    for _ in range(3):
        assert falla(ingresar(codigo(), clave="incorrecta"))
    assert falla(ingresar(codigo()))
    reloj.avanzar(14 * 60)
    assert falla(ingresar(codigo()))
    reloj.avanzar(61)
    assert ingresar(codigo()).status_code == 200


def test_los_fallos_deben_ser_seguidos(cuenta, ingresar, reloj):
    _, codigo = cuenta()
    for _ in range(3):
        assert falla(ingresar(codigo(), clave="incorrecta"))
        assert falla(ingresar(codigo(), clave="incorrecta"))
        reloj.avanzar(30)
        assert ingresar(codigo()).status_code == 200


def test_todos_los_fallos_responden_lo_mismo(cuenta, ingresar, enviar, monkeypatch):
    calculos = []
    original = services.check_password
    monkeypatch.setattr(services, "check_password", lambda *a: calculos.append(1) or original(*a))
    _, codigo = cuenta()
    cuenta(email="pendiente@example.com", estado="PENDIENTE")
    cuenta(email="bloqueada@example.com", estado="BLOQUEADA")
    intentos = [
        ingresar(codigo(), correo="nadie@example.com"),
        ingresar(codigo(), clave="incorrecta"),
        ingresar("000000" if codigo() != "000000" else "111111"),
        ingresar(correo="pendiente@example.com"),
        ingresar(correo="bloqueada@example.com"),
    ]
    assert all(map(falla, intentos))
    # El hash se calcula también sin cuenta: el tiempo no delata si el correo existe.
    assert len(calculos) == len(intentos)
    assert falla(enviar("ingresar", correo=CORREO))
    assert falla(enviar("ingresar", correo=CORREO, contrasena=CLAVE, rol="ADMIN_SISTEMA"))


# --- 23. Fuerza bruta de TOTP ---


@pytest.mark.parametrize("malo", [None, "malo"])
def test_el_codigo_malo_o_ausente_suma_al_mismo_contador(malo, cuenta, ingresar):
    usuario, codigo = cuenta()
    incorrecto = malo and next(c for c in ("000000", "111111", "222222", "333333") if c not in map(codigo, (-1, 0, 1)))
    for _ in range(3):
        assert falla(ingresar(incorrecto))
    usuario.refresh_from_db()
    assert usuario.bloqueado_hasta
    assert falla(ingresar(codigo()))


# --- 24. Reutilizar un código ---


def test_un_codigo_sirve_una_sola_vez(cuenta, ingresar, reloj):
    _, codigo = cuenta()
    usado = codigo()
    assert ingresar(usado).status_code == 200
    assert falla(ingresar(usado))
    reloj.avanzar(30)
    assert falla(ingresar(usado))
    assert ingresar(codigo()).status_code == 200


def test_despues_de_uno_nuevo_no_vale_el_anterior(cuenta, ingresar):
    _, codigo = cuenta()
    assert ingresar(codigo(1)).status_code == 200
    assert falla(ingresar(codigo()))


def test_un_codigo_valido_no_se_gasta_con_la_clave_mala(cuenta, ingresar):
    _, codigo = cuenta()
    assert falla(ingresar(codigo(), clave="incorrecta"))
    assert ingresar(codigo()).status_code == 200


# --- Sin rol ni plantel no hay token ---


def test_sin_membresia_activa_no_ingresa(cuenta, ingresar, fuente):
    _, codigo = cuenta()
    fuente.datos = None
    assert falla(ingresar(codigo()))


def test_si_identidades_no_responde_no_se_emite(cuenta, ingresar, fuente, monkeypatch):
    _, codigo = cuenta()

    def caido(usuario_id, **opciones):
        raise ServicioNoDisponible

    monkeypatch.setattr(fuente, "contexto", caido, raising=False)
    respuesta = ingresar(codigo())
    assert respuesta.status_code == 503 and "access" not in str(respuesta.json())
    # Con la clave mala sigue siendo 401: el 503 no sirve para adivinarla sin el segundo factor.
    assert falla(ingresar(codigo(), clave="incorrecta"))


def test_el_correo_no_se_repite_con_otras_mayusculas(cuenta):
    from django.db import IntegrityError

    cuenta()
    with pytest.raises(IntegrityError):
        Usuario.objects.create(correo=CORREO.upper(), password_hash="x")


def test_un_503_no_gasta_el_codigo(cuenta, ingresar, fuente, monkeypatch):
    usuario, codigo = cuenta()

    def caido(usuario_id, **opciones):
        raise ServicioNoDisponible

    with monkeypatch.context() as caida:
        caida.setattr(fuente, "contexto", caido, raising=False)
        assert ingresar(codigo()).status_code == 503
    usuario.refresh_from_db()
    assert (usuario.totp_ultimo_paso, usuario.intentos_fallidos) == (0, 0)
    assert ingresar(codigo()).status_code == 200
    assert falla(ingresar(codigo()))
