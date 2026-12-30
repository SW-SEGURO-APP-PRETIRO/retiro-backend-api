"""Renovar y cerrar sesión, reautenticación, bloqueo de cuenta y revocación (BE-1.3)."""
import time

import jwt
import pytest
import redis
from django.conf import settings

from cuentas import services, sesiones
from cuentas.errores import CuentaNoEncontrada, ServicioNoDisponible
from cuentas.identidades import Contexto
from shared import event_bus
from shared.jwt_auth import clave_jti_revocado, validar_access
from tests.conftest import CLAVE, CORREO, NUEVA
from tests.test_enrolamiento_y_recuperacion import confirmar, pedir

INVALIDO, FALLIDA = "TOKEN_INVALIDO", "REAUTENTICACION_FALLIDA"


def rechazo(respuesta) -> str:
    assert respuesta.status_code == 401, respuesta.json()
    error = respuesta.json()["error"]
    assert respuesta.has_header("WWW-Authenticate") == (error["codigo"] == INVALIDO)
    return error["codigo"]


def leer(token) -> dict:
    return jwt.decode(token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])


def firmar(token, **cambios) -> str:
    return jwt.encode({**leer(token), **cambios}, settings.JWT_PRIVATE_KEY, algorithm="RS256")


def vive(token) -> bool:
    """Lo que comprueba `shared/jwt_auth.py` en los otros servicios."""
    return not sesiones.revocada(leer(token)["jti"])


@pytest.fixture
def abrir(cuenta, ingresar, reloj):
    """Ingresa y deja listo un código nuevo. Devuelve `(usuario, código, tokens)`."""

    def _abrir(**opciones):
        usuario, codigo = cuenta(**opciones)
        tokens = ingresar(codigo(), correo=usuario.correo).json()["datos"]
        reloj.avanzar(30)
        return usuario, codigo, tokens

    return _abrir


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(event_bus, "publicar", lambda cola, evento: enviados.append((cola, evento)))
    return enviados


def reautenticar(enviar, tokens, codigo, clave=CLAVE):
    return enviar("reautenticar", access=tokens["access"], contrasena=clave, codigo_totp=codigo)


# --- Renovar ---


def test_renovar_da_un_access_normal_y_no_cambia_el_refresh(abrir, enviar, fuente):
    usuario, _, tokens = abrir()
    fuente.datos = Contexto(perfil_id=45, rol="GUARDIA", institucion_id=9)
    respuesta = enviar("refresh", refresh=tokens["refresh"])
    assert respuesta.status_code == 200 and respuesta["Cache-Control"] == "no-store"
    datos = respuesta.json()["datos"]
    assert set(datos) == {"access", "expira_en", "step_up"} and (datos["expira_en"], datos["step_up"]) == (900, False)
    claims = leer(datos["access"])
    validar_access(claims)
    # El rol y el plantel son los de ahora, no los del refresh.
    assert (claims["sub"], claims["rol"], claims["institucion_id"]) == (str(usuario.pk), "GUARDIA", 9)
    assert claims["step_up"] is False
    assert enviar("refresh", refresh=tokens["refresh"]).status_code == 200


def test_el_refresh_vence_a_los_siete_dias(abrir, enviar, reloj):
    _, _, tokens = abrir()
    reloj.avanzar(604_800 - 31)
    assert enviar("refresh", refresh=tokens["refresh"]).status_code == 200
    reloj.avanzar(1)
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO


def test_lo_que_no_es_un_refresh_valido_se_rechaza(abrir, enviar):
    _, _, tokens = abrir()
    refresh = tokens["refresh"]
    otra_firma = jwt.encode(leer(refresh), "x" * 32, algorithm="HS256")
    sin_firma = jwt.encode(leer(refresh), None, algorithm="none")
    malos = ("x", tokens["access"], otra_firma, sin_firma, firmar(refresh, step_up=True), 5, "")
    for malo in malos:
        assert rechazo(enviar("refresh", refresh=malo)) == INVALIDO
    assert rechazo(enviar("refresh")) == INVALIDO
    assert rechazo(enviar("refresh", refresh=refresh, rol="ADMIN_SISTEMA")) == INVALIDO


@pytest.mark.parametrize("estado", ["PENDIENTE", "BLOQUEADA"])
def test_una_cuenta_que_no_esta_activa_no_renueva(estado, abrir, enviar):
    usuario, _, tokens = abrir()
    usuario.estado_cuenta = estado
    usuario.save(update_fields=["estado_cuenta"])
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO


def test_sin_membresia_activa_no_se_renueva_ni_se_reautentica(abrir, enviar, fuente):
    _, codigo, tokens = abrir()
    fuente.datos = None
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO
    assert rechazo(reautenticar(enviar, tokens, codigo())) == INVALIDO


# --- Cerrar sesión ---


def test_cerrar_sesion_corta_todos_sus_tokens_y_no_los_de_otra(abrir, ingresar, enviar, reloj):
    _, codigo, tokens = abrir()
    otra = ingresar(codigo()).json()["datos"]
    reloj.avanzar(30)
    renovado = enviar("refresh", refresh=tokens["refresh"]).json()["datos"]
    delicado = reautenticar(enviar, renovado, codigo()).json()["datos"]
    respuesta = enviar("cerrar-sesion", access=renovado["access"], refresh=tokens["refresh"])
    assert respuesta.status_code == 200 and respuesta.json()["datos"] == {}
    suyos = (tokens["access"], tokens["refresh"], renovado["access"], delicado["access"])
    assert not any(map(vive, suyos))
    assert vive(otra["access"]) and enviar("refresh", refresh=otra["refresh"]).status_code == 200
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO
    assert rechazo(reautenticar(enviar, tokens, codigo())) == INVALIDO
    assert rechazo(enviar("cerrar-sesion", access=tokens["access"], refresh=tokens["refresh"])) == INVALIDO


def test_si_un_token_no_sirve_no_se_revoca_ninguno(abrir, enviar):
    _, _, mios = abrir()
    _, _, ajenos = abrir(email="ajena@example.com")
    assert rechazo(enviar("cerrar-sesion", access=mios["access"], refresh=ajenos["refresh"])) == INVALIDO
    assert rechazo(enviar("cerrar-sesion", access=mios["access"], refresh=mios["access"])) == INVALIDO
    assert rechazo(enviar("cerrar-sesion", access=mios["refresh"], refresh=mios["refresh"])) == INVALIDO
    assert rechazo(enviar("cerrar-sesion", refresh=mios["refresh"])) == INVALIDO
    assert all(map(vive, (mios["access"], mios["refresh"], ajenos["access"], ajenos["refresh"])))


def test_la_revocacion_dura_lo_que_le_queda_al_token(abrir, enviar, redis_falso):
    usuario, _, tokens = abrir()
    enviar("cerrar-sesion", access=tokens["access"], refresh=tokens["refresh"])
    for token in (tokens["access"], tokens["refresh"]):
        claims = leer(token)
        assert redis_falso.datos[clave_jti_revocado(claims["jti"])][1] == claims["exp"]
    assert sesiones.vigentes(usuario.pk) == {}


# --- Reautenticación ---


def test_reautenticar_da_step_up_por_cinco_minutos(abrir, enviar):
    _, codigo, tokens = abrir()
    respuesta = reautenticar(enviar, tokens, codigo())
    assert respuesta.status_code == 200, respuesta.json()
    datos = respuesta.json()["datos"]
    assert set(datos) == {"access", "expira_en", "step_up"} and (datos["expira_en"], datos["step_up"]) == (300, True)
    claims = leer(datos["access"])
    validar_access(claims)
    assert claims["step_up"] is True and claims["exp"] - claims["iat"] == 300
    # El access anterior sigue valiendo y renovar no arrastra la marca.
    assert vive(tokens["access"])
    assert leer(enviar("refresh", refresh=tokens["refresh"]).json()["datos"]["access"])["step_up"] is False


def test_la_marca_vence_y_no_se_renueva_sola(abrir, enviar, reloj):
    _, codigo, tokens = abrir()
    delicado = reautenticar(enviar, tokens, codigo()).json()["datos"]
    reloj.avanzar(299)
    leer(delicado["access"])
    reloj.avanzar(1)
    with pytest.raises(jwt.ExpiredSignatureError):
        leer(delicado["access"])
    assert rechazo(reautenticar(enviar, delicado, codigo())) == INVALIDO


def test_exige_los_dos_factores_y_un_codigo_sin_usar(abrir, enviar, reloj):
    _, codigo, tokens = abrir()
    bueno = codigo()
    assert rechazo(reautenticar(enviar, tokens, bueno, clave="incorrecta")) == FALLIDA
    assert rechazo(enviar("reautenticar", access=tokens["access"], contrasena=CLAVE)) == FALLIDA
    assert rechazo(enviar("reautenticar", contrasena=CLAVE, codigo_totp=bueno)) == INVALIDO
    assert rechazo(enviar("reautenticar", access=tokens["refresh"], contrasena=CLAVE, codigo_totp=bueno)) == INVALIDO
    assert reautenticar(enviar, tokens, bueno).status_code == 200
    assert rechazo(reautenticar(enviar, tokens, bueno)) == FALLIDA


def test_tres_fallos_bloquean_solo_la_reautenticacion(abrir, ingresar, enviar, reloj):
    usuario, codigo, tokens = abrir()
    respuestas = [reautenticar(enviar, tokens, codigo(), clave="incorrecta") for _ in range(3)]
    respuestas.append(reautenticar(enviar, tokens, codigo()))
    # El bloqueo responde igual que un fallo.
    assert len({r.content for r in respuestas}) == 1 and rechazo(respuestas[-1]) == FALLIDA
    usuario.refresh_from_db()
    assert (usuario.intentos_fallidos, usuario.bloqueado_hasta) == (0, None)
    nuevos = ingresar(codigo()).json()["datos"]
    reloj.avanzar(14 * 60)
    # Una sesión nueva no salta el bloqueo: es de la cuenta.
    assert rechazo(reautenticar(enviar, nuevos, codigo())) == FALLIDA
    reloj.avanzar(60)
    nuevos = ingresar(codigo()).json()["datos"]
    reloj.avanzar(30)
    assert reautenticar(enviar, nuevos, codigo()).status_code == 200


def test_los_fallos_del_ingreso_no_bloquean_la_reautenticacion(abrir, ingresar, enviar):
    _, codigo, tokens = abrir()
    for _ in range(3):
        ingresar(codigo(), clave="incorrecta")
    assert reautenticar(enviar, tokens, codigo()).status_code == 200
    # Ni cierran la sesión: si no, cualquiera que sepa el correo podría sacar a su dueño.
    assert vive(tokens["access"]) and enviar("refresh", refresh=tokens["refresh"]).status_code == 200


# --- Bloqueo de la cuenta y recuperación ---


def test_bloquear_revoca_todo_y_avisa(
    abrir, ingresar, enviar, cola, reloj, redis_falso, django_capture_on_commit_callbacks
):
    usuario, codigo, tokens = abrir()
    _, _, ajenos = abrir(email="ajena@example.com")
    delicado = reautenticar(enviar, tokens, codigo()).json()["datos"]
    with django_capture_on_commit_callbacks(execute=True):
        services.bloquear_cuenta(usuario.pk, actor_id=1)
    assert not any(map(vive, (tokens["access"], tokens["refresh"], delicado["access"])))
    assert vive(ajenos["access"]) and vive(ajenos["refresh"])
    reloj.avanzar(30)
    assert ingresar(codigo()).status_code == 401
    ((nombre, evento),) = cola
    assert nombre == "retiros.revocaciones"
    assert evento.pop("ocurrido_en")
    assert evento.pop("event_id")
    assert evento.pop("version") == event_bus.VERSION_EVENTO
    assert evento == {"tipo": "cuenta.bloqueada", "institucion_id": None, "actor_id": 1, "usuario_id": usuario.pk}
    assert CORREO not in str(cola)
    assert redis_falso.get(f"retiros:cuenta_revocada:{usuario.pk}:todos")


def test_si_redis_falla_la_cuenta_queda_bloqueada_y_se_puede_repetir(
    abrir, enviar, cola, redis_falso, monkeypatch, django_capture_on_commit_callbacks
):
    usuario, _, tokens = abrir()

    def caido(*args, **opciones):
        raise redis.ConnectionError

    with monkeypatch.context() as caida:
        caida.setattr(redis_falso, "hgetall", caido)
        # El aviso ya se confirmó: se publica aunque esta llamada responda 503.
        with django_capture_on_commit_callbacks() as al_confirmar:
            with pytest.raises(ServicioNoDisponible):
                services.bloquear_cuenta(usuario.pk, actor_id=1)
    for pendiente in al_confirmar:
        pendiente()
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO
    # Repetir el bloqueo manda otro aviso, y los dos anulan lo mismo.
    with django_capture_on_commit_callbacks(execute=True):
        services.bloquear_cuenta(usuario.pk, actor_id=1)
    assert not vive(tokens["access"]) and len(cola) == 2


def test_bloquear_una_cuenta_inexistente(db, cola):
    with pytest.raises(CuentaNoEncontrada):
        services.bloquear_cuenta(999, actor_id=1)
    assert cola == []


def test_recuperar_la_clave_cierra_las_sesiones(abrir, enviar):
    _, _, tokens = abrir()
    token = pedir(enviar)
    assert confirmar(enviar, token, "corta").status_code == 400 and vive(tokens["access"])
    assert confirmar(enviar, token, NUEVA).status_code == 200
    assert not vive(tokens["access"]) and not vive(tokens["refresh"])


# --- Redis ---


def test_la_lista_no_acumula_tokens_vencidos(abrir, enviar, reloj):
    usuario, _, tokens = abrir()
    for _ in range(5):
        reloj.avanzar(900)
        enviar("refresh", refresh=tokens["refresh"])
    assert len(sesiones._vigentes(usuario.pk)) == 2
    assert min(sesiones.vigentes(usuario.pk).values()) > time.time()


def test_si_redis_no_responde_no_se_emite_nada(abrir, ingresar, enviar, redis_falso, monkeypatch):
    usuario, codigo, tokens = abrir()

    def caido(*args, **opciones):
        raise redis.TimeoutError

    with monkeypatch.context() as caida:
        for orden in ("exists", "hgetall"):
            caida.setattr(redis_falso, orden, caido)
        respuestas = [
            ingresar(codigo()),
            enviar("refresh", refresh=tokens["refresh"]),
            enviar("cerrar-sesion", access=tokens["access"], refresh=tokens["refresh"]),
            reautenticar(enviar, tokens, codigo()),
        ]
    assert [r.status_code for r in respuestas] == [503] * 4
    # El código no se gastó.
    assert reautenticar(enviar, tokens, codigo()).status_code == 200
