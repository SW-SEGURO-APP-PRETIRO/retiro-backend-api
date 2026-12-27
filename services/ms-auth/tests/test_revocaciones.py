"""Cierre de sesiones por `auth.revocaciones` y plantel suspendido (#84)."""
import json
import uuid
from types import SimpleNamespace

import pytest
import redis
from django.core.management import call_command
from django.db import OperationalError

from cuentas import revocaciones, sesiones
from cuentas.identidades import Contexto
from cuentas.management.commands import consumir_revocaciones
from shared import event_bus
from tests.conftest import CORREO
from tests.test_sesiones import INVALIDO, abrir, leer, reautenticar, rechazo, vive  # noqa: F401

COLA = "auth.revocaciones"


def aviso(institucion_id=7, **cambios) -> dict:
    """Como lo arma `ms-instituciones` al suspender."""
    return {
        "version": "1.0", "event_id": str(uuid.uuid4()), "tipo": "institucion.estado",
        "institucion_id": institucion_id, "estado": "SUSPENDIDA", "accion": "SUSPENDIDA",
        "revocar_tokens": True, "actor_id": 1, "motivo": "Mora", "ip_origen": None, **cambios,
    }


def baja(usuario_id, institucion_id=7, **cambios) -> dict:
    """Como se acordó en el issue #41."""
    return {
        "version": "1.0", "event_id": str(uuid.uuid4()), "tipo": "membresia.desactivada",
        "ocurrido_en": "2026-12-15T10:29:00-05:00", "institucion_id": institucion_id, "actor_id": 10,
        "membresia_id": 25, "usuario_id": usuario_id, "perfil_id": 18, "rol": "PADRE", **cambios,
    }


@pytest.fixture
def plantel(redis_falso):
    """Lo que hace `ms-instituciones` en Redis."""
    return SimpleNamespace(
        suspender=lambda i=7: redis_falso.sadd("instituciones_suspendidas", str(i)),
        reactivar=lambda i=7: redis_falso.srem("instituciones_suspendidas", str(i)),
    )


@pytest.fixture
def recibir(monkeypatch):
    """Pasa mensajes por el `consumir` real con un canal de mentira. Devuelve lo que llegó a la DLQ."""

    def _recibir(*mensajes):
        pendientes = [m if isinstance(m, bytes) else json.dumps(m).encode() for m in mensajes]
        apartados, confirmados = [], []

        class Canal:
            queue_declare = basic_qos = lambda self, **opciones: None

            def basic_publish(self, *, routing_key, body, **opciones):
                (pendientes if routing_key == COLA else apartados).append(body)

            def basic_ack(self, delivery_tag):
                confirmados.append(delivery_tag)

            def basic_consume(self, *, queue, on_message_callback):
                assert queue == COLA
                self.atender = on_message_callback

            def start_consuming(self):
                while pendientes:
                    assert len(confirmados) < 50, "el mensaje da vueltas sin fin"
                    self.atender(self, SimpleNamespace(delivery_tag=1), None, pendientes.pop(0))

        monkeypatch.setattr(event_bus, "_conexion", lambda: SimpleNamespace(channel=Canal))
        call_command("consumir_revocaciones")
        return apartados

    return _recibir


def tokens_de(datos) -> tuple:
    return datos["access"], datos["refresh"]


# --- Suspender y reactivar ---


def test_suspender_cierra_ese_plantel_y_ningun_otro(abrir, enviar, fuente, plantel, recibir, eventos):  # noqa: F811
    usuario, codigo, mios = abrir()
    delicado = reautenticar(enviar, mios, codigo()).json()["datos"]
    fuente.datos = Contexto(perfil_id=46, rol="GUARDIA", institucion_id=8)
    _, _, ajenos = abrir(email="ajena@example.com")
    plantel.suspender()
    eventos.clear()
    assert recibir(aviso()) == []
    assert not any(map(vive, (*tokens_de(mios), delicado["access"])))
    assert all(map(vive, tokens_de(ajenos)))
    assert enviar("refresh", refresh=ajenos["refresh"]).status_code == 200
    (evento,) = eventos
    assert (evento["tipo"], evento["actor_id"]) == ("cuenta.sesiones_cerradas", 1)
    assert evento["detalle"] == {"usuario_id": usuario.pk, "motivo": "plantel_suspendido"}
    assert CORREO not in str(eventos)


def test_suspendido_no_ingresa_renueva_ni_reautentica_aunque_el_aviso_no_llegue(
    abrir, ingresar, enviar, plantel, reloj  # noqa: F811
):
    _, codigo, tokens = abrir()
    plantel.suspender()
    respuesta = ingresar(codigo())
    # Responde igual que una clave incorrecta: no dice que el plantel está suspendido.
    assert respuesta.status_code == 401 and respuesta.content == ingresar(codigo(), clave="incorrecta").content
    reloj.avanzar(30)
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO
    assert rechazo(reautenticar(enviar, tokens, codigo())) == INVALIDO


def test_al_reactivar_se_ingresa_pero_lo_cerrado_no_revive(abrir, ingresar, enviar, plantel, recibir):  # noqa: F811
    _, codigo, viejos = abrir()
    plantel.suspender()
    recibir(aviso())
    plantel.reactivar()
    recibir(aviso(estado="ACTIVA", accion="REACTIVADA", revocar_tokens=False))
    nuevos = ingresar(codigo()).json()["datos"]
    assert all(map(vive, tokens_de(nuevos)))
    assert enviar("refresh", refresh=nuevos["refresh"]).status_code == 200
    assert not any(map(vive, tokens_de(viejos)))
    assert rechazo(enviar("refresh", refresh=viejos["refresh"])) == INVALIDO


def test_admin_sistema_no_se_ve_afectado(abrir, ingresar, enviar, plantel, recibir):  # noqa: F811
    usuario, codigo, _ = abrir()
    usuario.es_admin_sistema = True
    usuario.save(update_fields=["es_admin_sistema"])
    tokens = ingresar(codigo()).json()["datos"]
    assert leer(tokens["access"])["rol"] == "ADMIN_SISTEMA"
    plantel.suspender()
    recibir(aviso(), baja(usuario.pk))
    assert all(map(vive, tokens_de(tokens)))
    assert enviar("refresh", refresh=tokens["refresh"]).status_code == 200


# --- Baja de membresía ---


def test_la_baja_cierra_solo_esa_cuenta(abrir, recibir, eventos):  # noqa: F811
    usuario, _, mios = abrir()
    _, _, ajenos = abrir(email="ajena@example.com")
    eventos.clear()
    assert recibir(baja(usuario.pk)) == []
    assert not any(map(vive, tokens_de(mios))) and all(map(vive, tokens_de(ajenos)))
    assert [e["detalle"]["motivo"] for e in eventos] == ["membresia_desactivada"]


def test_una_baja_atrasada_no_cierra_la_sesion_en_otro_plantel(abrir, enviar, fuente, recibir):  # noqa: F811
    usuario, _, tokens = abrir()
    # La persona pasó al plantel 9 y su sesión la sigue al renovar.
    fuente.datos = Contexto(perfil_id=45, rol="PADRE", institucion_id=9)
    nuevo = enviar("refresh", refresh=tokens["refresh"]).json()["datos"]
    recibir(baja(usuario.pk, 7), aviso(7))
    assert vive(nuevo["access"]) and vive(tokens["refresh"]) and not vive(tokens["access"])
    recibir(aviso(9))
    assert not vive(nuevo["access"]) and not vive(tokens["refresh"])


# --- Avisos repetidos, desordenados y mal formados ---


def test_un_aviso_repetido_no_cierra_lo_que_se_abrio_despues(abrir, ingresar, plantel, recibir):  # noqa: F811
    _, codigo, viejos = abrir()
    repetido = aviso()
    recibir(repetido)
    nuevos = ingresar(codigo()).json()["datos"]
    recibir(repetido)
    assert all(map(vive, tokens_de(nuevos))) and not any(map(vive, tokens_de(viejos)))


def test_los_avisos_al_reves_no_dejan_tokens_vivos_ni_bloquean(abrir, ingresar, plantel, recibir):  # noqa: F811
    _, codigo, viejos = abrir()
    recibir(aviso(estado="ACTIVA", accion="REACTIVADA", revocar_tokens=False), aviso())
    assert not any(map(vive, tokens_de(viejos)))
    assert ingresar(codigo()).status_code == 200


@pytest.mark.parametrize(
    "malo",
    [
        b"no es json", b"[1]", b"{}", b'{"tipo": ["institucion.estado"]}',
        {"tipo": "otro.tipo", "institucion_id": 7},
        aviso(None), aviso("7"), aviso(True), aviso(0), aviso(10**30), aviso([7]),
        aviso(revocar_tokens="true"), aviso(revocar_tokens=None),
        baja(None), baja("1"), baja(1, None),
        aviso("7", _reintentos="x"), aviso("7", _reintentos=-(10**9)), aviso("7", _reintentos=[]),
    ],
)
def test_lo_mal_formado_se_aparta_y_el_proceso_sigue(malo, abrir, recibir):  # noqa: F811
    _, _, tokens = abrir()
    assert len(recibir(malo)) == 1 and all(map(vive, tokens_de(tokens)))
    # El siguiente aviso, bien formado, se atiende.
    assert len(recibir(malo, aviso())) == 1 and not any(map(vive, tokens_de(tokens)))


def test_sin_event_id_o_con_actor_raro_igual_se_cierra(abrir, recibir, eventos):  # noqa: F811
    _, _, tokens = abrir()
    raro = aviso(actor_id="admin@example.com")
    del raro["event_id"]
    assert recibir(raro) == []
    assert not any(map(vive, tokens_de(tokens))) and eventos[-1]["actor_id"] is None


def test_autorizacion_revocada_no_es_un_error_ni_cierra_nada(abrir, recibir):  # noqa: F811
    _, _, tokens = abrir()
    assert recibir({"tipo": "autorizacion.revocada", "institucion_id": 7}) == []
    assert all(map(vive, tokens_de(tokens)))


# --- Suspensión en medio de una emisión ---


@pytest.mark.parametrize("momento", [1, 2])
def test_suspender_en_medio_del_ingreso(momento, cuenta, ingresar, plantel, recibir, monkeypatch):
    """Llega justo después de mirar la suspensión, con el token ya anotado."""
    _, codigo = cuenta()
    mirar, veces = sesiones.plantel_suspendido, []

    def mirar_y_suspender(institucion_id):
        antes = mirar(institucion_id)
        veces.append(1)
        if len(veces) == momento:
            plantel.suspender()
        return antes

    monkeypatch.setattr(sesiones, "plantel_suspendido", mirar_y_suspender)
    respuesta = ingresar(codigo())
    recibir(aviso())
    if momento == 1:
        assert respuesta.status_code == 401
    else:
        assert not any(map(vive, tokens_de(respuesta.json()["datos"])))


# --- Sesiones anteriores al cambio ---


def quitar_plantel(redis_falso, usuario):
    clave = f"sesiones:{usuario.pk}"
    for jti, valor in redis_falso.hgetall(clave).items():
        redis_falso.hset(clave, jti, valor.rsplit(":", 1)[0])


def test_una_sesion_sin_plantel_no_se_renueva_pero_se_puede_cerrar(abrir, enviar, redis_falso):  # noqa: F811
    usuario, _, tokens = abrir()
    quitar_plantel(redis_falso, usuario)
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == INVALIDO
    assert enviar("cerrar-sesion", access=tokens["access"], refresh=tokens["refresh"]).status_code == 200


def test_la_baja_cierra_tambien_las_sesiones_sin_plantel(abrir, recibir, redis_falso):  # noqa: F811
    usuario, _, tokens = abrir()
    quitar_plantel(redis_falso, usuario)
    recibir(baja(usuario.pk))
    assert not any(map(vive, tokens_de(tokens)))


# --- Caídas ---


def test_si_no_se_puede_mirar_la_suspension_no_se_emite(abrir, ingresar, enviar, redis_falso, monkeypatch):  # noqa: F811
    _, codigo, tokens = abrir()

    def caido(*args):
        raise redis.ConnectionError

    with monkeypatch.context() as caida:
        caida.setattr(redis_falso, "sismember", caido, raising=False)
        respuestas = [
            ingresar(codigo()),
            enviar("refresh", refresh=tokens["refresh"]),
            reautenticar(enviar, tokens, codigo()),
        ]
    assert [r.status_code for r in respuestas] == [503] * 3


@pytest.mark.parametrize("falla", ["redis", "base"])
def test_una_caida_no_pierde_el_aviso(falla, abrir, recibir, redis_falso, monkeypatch):  # noqa: F811
    _, _, tokens = abrir()
    esperas = []
    modulo, nombre = (redis_falso, "smembers") if falla == "redis" else (revocaciones, "_cerrar")
    original = getattr(modulo, nombre)

    def intermitente(*args):
        # Más caídas que los 3 reintentos de `consumir`.
        if len(esperas) < 6:
            raise redis.ConnectionError if falla == "redis" else OperationalError
        return original(*args)

    monkeypatch.setattr(modulo, nombre, intermitente, raising=False)
    monkeypatch.setattr(consumir_revocaciones.time, "sleep", esperas.append)
    assert recibir(aviso()) == []
    assert len(esperas) == 6 and not any(map(vive, tokens_de(tokens)))
