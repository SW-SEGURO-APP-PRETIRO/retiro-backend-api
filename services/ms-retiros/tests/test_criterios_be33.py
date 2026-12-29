"""Criterios de aceptación de BE-3.3 (#33): pases grupales y revocaciones, con los ataques a cada uno."""
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import redis
from django.core.management import call_command
from django.db import OperationalError

from retiros import revocaciones, vigencia
from retiros.consumo import AutorizacionNegada, PaseConsumido, PaseVencido
from retiros.firma import firma_valida
from retiros.management.commands import consumir_revocaciones
from retiros.models import PaseEstudiante, PaseQR, SesionSalida
from shared import event_bus
from tests.conftest import (
    CUENTA,
    DEL_FIJO,
    DEL_FIJO_HERMANO,
    DEL_PADRE,
    DEL_PADRE_HERMANO,
    ESTUDIANTE,
    FIJO,
    HERMANO,
    OTRO_PADRE,
    OTRO_PLANTEL,
    PLANTEL,
    TEMPORAL,
    abrir,
    cliente,
    escanear,
    estatico,
    local,
    rotar,
)

pytestmark = pytest.mark.django_db
COLA = "retiros.revocaciones"


@pytest.fixture(autouse=True)
def mediodia(reloj):
    """Todas empiezan a las 12:00 del primer día del temporal."""


def ingreso(hace: int = 600, **opciones):
    """Cliente con un access emitido hace tantos segundos."""
    emitido = int(time.time()) - hace
    return cliente(iat=emitido, exp=emitido + 900, **opciones)


def fecha(hace: int) -> str:
    return (datetime.now(UTC) - timedelta(seconds=hace)).isoformat()


# Los tres avisos, con los campos que publica cada servicio.


def bloqueo(usuario_id=CUENTA, hace=300, **cambios) -> dict:
    """ms-auth, `bloquear_cuenta`."""
    return {
        "event_id": "b-1", "version": "1.0", "tipo": "cuenta.bloqueada", "ocurrido_en": fecha(hace),
        "institucion_id": None, "actor_id": 1, "usuario_id": usuario_id, **cambios,
    }


def baja(usuario_id=CUENTA, institucion_id=PLANTEL, hace=300, **cambios) -> dict:
    """ms-identidades, `dar_de_baja`."""
    return {
        "event_id": "m-1", "version": "1.0", "tipo": "membresia.desactivada", "ocurrido_en": fecha(hace),
        "institucion_id": institucion_id, "actor_id": 10, "membresia_id": 7, "usuario_id": usuario_id,
        "perfil_id": 18, "rol": "PADRE", **cambios,
    }


def revocada(autorizacion_id=DEL_PADRE, institucion_id=PLANTEL, **cambios) -> dict:
    """ms-cuidadores, `_evento_revocada`."""
    return {
        "version": "1.0", "event_id": "a-1", "tipo": "autorizacion.revocada", "ocurrido_en": fecha(300),
        "institucion_id": institucion_id, "actor_id": 10, "autorizacion_id": autorizacion_id,
        "estudiante_id": ESTUDIANTE, "cuidador_id": 50, "perfil_id": 10, "revocada_en": fecha(300), **cambios,
    }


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
        # Cerraría la conexión donde pytest guarda la transacción de la prueba.
        monkeypatch.setattr(consumir_revocaciones, "close_old_connections", lambda: None)
        call_command("consumir_revocaciones")
        return apartados

    return _recibir


def grupal(quien=None):
    return abrir(quien, DEL_PADRE, DEL_PADRE_HERMANO)


def estados() -> list[str]:
    return list(PaseQR.objects.order_by("pk").values_list("estado", flat=True))


# --- Solo agrupa hermanos del mismo padre con la misma hora de salida ---


def test_un_codigo_para_los_hermanos_y_se_consume_una_vez():
    sesion = grupal().json()
    codigo = rotar(sesion["sesion_id"]).json()["token"]
    pase = escanear(codigo)
    assert list(pase.estudiantes.order_by("pk").values_list("estudiante_id", "autorizacion_id")) == [
        (ESTUDIANTE, DEL_PADRE), (HERMANO, DEL_PADRE_HERMANO),
    ]
    with pytest.raises(PaseConsumido):
        escanear(codigo)


@pytest.mark.parametrize("campo", ["especial", "curso"])
def test_con_horas_distintas_409(red, campo):
    if campo == "especial":
        red.hermano["hora_salida_especial"] = "11:00:00"
    else:
        red.otro_curso["hora_salida"] = "14:00:00"
    assert grupal().status_code == 409
    assert not PaseQR.objects.exists() and not SesionSalida.objects.exists()


def test_la_hora_especial_igual_a_la_del_curso_si_agrupa(red):
    red.hermano["hora_salida_especial"] = "13:00:00"
    red.otro_curso["hora_salida"] = "14:00:00"
    assert grupal().status_code == 201


def test_el_padre_no_agrega_un_estudiante_ajeno(red):
    red.autorizaciones[DEL_PADRE_HERMANO].update(perfil_id=OTRO_PADRE, cuidador_id=60)
    for ajena in (DEL_PADRE_HERMANO, DEL_FIJO, TEMPORAL, 999):
        respuesta = abrir(None, DEL_PADRE, ajena, padre_id=10, perfil_id=OTRO_PADRE)
        assert (respuesta.status_code, respuesta.json()) == (404, {"detalle": "La autorización no existe."})
    assert not PaseQR.objects.exists()


def test_el_fijo_agrupa_solo_a_los_hijos_de_un_mismo_padre(red, fijo_visible):
    fijo = cliente("CUIDADOR_FIJO", FIJO)
    assert abrir(fijo, DEL_FIJO, DEL_FIJO_HERMANO).status_code == 201
    red.solicitantes[DEL_FIJO_HERMANO] = OTRO_PADRE
    PaseEstudiante.objects.all().delete()
    PaseQR.objects.all().delete()
    # Decirlo en el cuerpo no cambia quién lo autorizó.
    assert abrir(fijo, DEL_FIJO, DEL_FIJO_HERMANO, solicitada_por_perfil_id=10).status_code == 409
    assert not PaseQR.objects.exists()


def test_dos_autorizaciones_del_mismo_estudiante_409(red):
    red.autorizaciones[DEL_PADRE_HERMANO]["estudiante_id"] = ESTUDIANTE
    assert grupal().status_code == 409


def test_uno_sin_autorizacion_no_deja_salir_al_grupo(red):
    codigo = grupal().json()["token"]
    red.autorizaciones[DEL_PADRE_HERMANO].update(puede_retirar=False, motivo="NO_VIGENTE")
    # Aunque el aviso todavía no llegue: no se emite, no rota y la puerta lo rechaza.
    assert grupal().status_code == 403
    assert rotar(SesionSalida.objects.get().pk).status_code == 403
    with pytest.raises(AutorizacionNegada):
        escanear(codigo)


def test_un_codigo_vivo_por_estudiante():
    """Abrir para uno solo cierra el grupal que lo incluía, y al revés."""
    grupal()
    abrir(None, DEL_PADRE_HERMANO)
    abrir(None, DEL_PADRE)
    assert estados() == ["EXPIRADO", "VIGENTE", "VIGENTE"]
    grupal()
    assert estados() == ["EXPIRADO", "EXPIRADO", "EXPIRADO", "VIGENTE"]


# --- El QR grupal muere entero y se reemite con los demás ---


def test_revocar_a_un_hijo_anula_el_grupal_y_se_reemite_con_el_otro(red, recibir):
    sesion = grupal().json()
    red.autorizaciones[DEL_PADRE_HERMANO].update(puede_retirar=False, motivo="NO_VIGENTE")
    assert recibir(revocada(DEL_PADRE_HERMANO)) == []
    pase = PaseQR.objects.get()
    assert pase.estado == "ANULADO" and firma_valida(pase)
    assert SesionSalida.objects.get().estado == "ANULADA"
    with pytest.raises(PaseVencido) as rechazo:
        escanear(sesion["token"])
    assert rechazo.value.motivo == "ANULADO"
    red.autorizaciones[DEL_PADRE_HERMANO].update(puede_retirar=True)
    assert rotar(sesion["sesion_id"]).status_code == 403
    # El otro hijo sigue autorizado.
    nuevo = abrir(None, DEL_PADRE)
    assert nuevo.status_code == 201
    assert [e.estudiante_id for e in escanear(nuevo.json()["token"]).estudiantes.all()] == [ESTUDIANTE]


def test_revocar_no_toca_los_pases_de_otras_autorizaciones(fijo_visible, recibir):
    abrir(), estatico(), abrir(cliente("CUIDADOR_FIJO", FIJO), DEL_FIJO)
    recibir(revocada(TEMPORAL))
    assert estados() == ["VIGENTE", "ANULADO", "VIGENTE"]


def test_una_revocacion_de_otro_plantel_no_anula_nada(recibir):
    grupal()
    assert recibir(revocada(institucion_id=OTRO_PLANTEL)) == []
    assert estados() == ["VIGENTE"]


# --- Cuenta bloqueada y membresía dada de baja ---


@pytest.mark.parametrize("aviso", [bloqueo, baja])
def test_mueren_los_dinamicos_y_los_estaticos_que_pidio_ese_padre(aviso, recibir):
    codigos = [r.json()["token"] for r in (grupal(ingreso()), estatico(ingreso()))]
    assert recibir(aviso()) == []
    assert estados() == ["ANULADO", "ANULADO"]
    assert all(firma_valida(p) for p in PaseQR.objects.all())
    for codigo in codigos:
        with pytest.raises(PaseVencido):
            escanear(codigo)


def test_la_baja_solo_vale_en_su_plantel_y_el_bloqueo_en_todos(recibir):
    abrir(ingreso())
    assert recibir(baja(institucion_id=OTRO_PLANTEL)) == []
    assert estados() == ["VIGENTE"]
    recibir(bloqueo())
    assert estados() == ["ANULADO"]


def test_otra_cuenta_no_se_ve_afectada(recibir):
    abrir(ingreso()), estatico(ingreso())
    assert recibir(bloqueo(501), baja(501)) == []
    assert estados() == ["VIGENTE", "VIGENTE"]


@pytest.mark.parametrize("aviso", [bloqueo, baja])
def test_la_cuenta_revocada_no_vuelve_a_emitir(aviso, recibir):
    """Aunque su access todavía no figure como revocado en Redis."""
    viejo = ingreso()
    sesion_id = abrir(viejo).json()["sesion_id"]
    recibir(aviso())
    respuestas = [abrir(viejo), grupal(viejo), estatico(viejo), rotar(sesion_id, viejo)]
    assert [r.status_code for r in respuestas] == [401] * 4
    assert respuestas[0]["WWW-Authenticate"].startswith("Bearer")
    assert estados() == ["ANULADO"]


def test_una_peticion_que_ya_estaba_en_curso_no_deja_un_pase_vivo(recibir, monkeypatch):
    """El aviso se atiende entre las consultas a otros servicios y la creación del pase."""
    from retiros import emision

    original = emision._horario

    def horario_y_bloqueo(*args):
        recibir(bloqueo())
        return original(*args)

    monkeypatch.setattr(emision, "_horario", horario_y_bloqueo)
    assert estatico(ingreso()).status_code == 401
    assert not PaseQR.objects.exists()


def test_una_autorizacion_revocada_en_medio_de_la_emision(recibir, monkeypatch):
    from retiros import emision

    original = emision._horario

    def horario_y_revocacion(*args):
        recibir(revocada(DEL_PADRE_HERMANO))
        return original(*args)

    monkeypatch.setattr(emision, "_horario", horario_y_revocacion)
    assert grupal().status_code == 403
    assert not PaseQR.objects.exists()


def test_emitido_despues_del_bloqueo_con_un_access_viejo_tambien_muere(recibir):
    """El aviso tarda: `creado_en` es posterior al bloqueo, pero el access es anterior."""
    estatico(ingreso(hace=600))
    recibir(bloqueo(hace=300))
    assert estados() == ["ANULADO"]


# --- Avisos viejos, repetidos y desordenados ---


def test_un_aviso_viejo_no_anula_lo_emitido_despues_del_desbloqueo(recibir):
    nuevo = ingreso(hace=60)
    sesion_id = grupal(nuevo).json()["sesion_id"]
    estatico(nuevo)
    recibir(bloqueo(hace=300), baja(hace=300))
    assert estados() == ["VIGENTE", "VIGENTE"]
    # La marca tampoco le impide seguir.
    assert rotar(sesion_id, nuevo).status_code == 200


def test_repetir_el_aviso_no_cambia_nada(recibir):
    abrir(ingreso()), estatico(ingreso())
    aviso = bloqueo()
    recibir(aviso, aviso)
    antes = list(PaseQR.objects.values())
    nuevo = ingreso(hace=60)
    assert estatico(nuevo).status_code == 201
    assert recibir(aviso) == []
    assert list(PaseQR.objects.exclude(estado="VIGENTE").values()) == antes
    assert estados() == ["ANULADO", "ANULADO", "VIGENTE"]


def test_un_aviso_atrasado_no_acorta_uno_mas_nuevo(recibir):
    recibir(bloqueo(hace=100), bloqueo(hace=500))
    assert abrir(ingreso(hace=300)).status_code == 401


def test_una_fecha_futura_no_bloquea_los_ingresos_siguientes(recibir, reloj):
    reloj(datetime.now(UTC) - timedelta(seconds=300))
    recibir(bloqueo(ocurrido_en="2999-01-01T00:00:00+00:00"))
    assert vigencia.cuenta_revocada(vigencia.Emisor(CUENTA, PLANTEL, datetime.now(UTC))) is False


def test_un_pase_ya_usado_sigue_usado(recibir):
    codigo = abrir(ingreso()).json()["token"]
    escanear(codigo)
    recibir(bloqueo(), revocada())
    assert estados() == ["USADO"]
    with pytest.raises(PaseConsumido):
        escanear(codigo)


# --- El estático después de anularse ---


def test_tras_el_desbloqueo_el_estatico_es_otro_codigo(recibir):
    viejo = estatico(ingreso()).json()["token"]
    recibir(bloqueo())
    respuesta = estatico(ingreso(hace=60))
    assert respuesta.status_code == 201 and respuesta.json()["token"] != viejo
    escanear(respuesta.json()["token"])
    with pytest.raises(PaseVencido):
        escanear(viejo)


def test_reemitir_el_estatico_no_regala_un_segundo_retiro_el_mismo_dia(recibir, reloj):
    escanear(estatico(ingreso()).json()["token"])
    recibir(bloqueo())
    nuevo = estatico(ingreso(hace=60)).json()["token"]
    with pytest.raises(PaseConsumido):
        escanear(nuevo)
    reloj(local("12:30", "2027-01-12"))
    escanear(nuevo)


def test_la_puerta_niega_un_codigo_vigente_si_la_cuenta_ya_esta_marcada():
    """La marca basta: no hace falta que el worker haya pasado la fila a ANULADO."""
    codigo = estatico(ingreso()).json()["token"]
    vigencia.anotar_cuenta(CUENTA, None, datetime.now(UTC))
    with pytest.raises(PaseVencido) as rechazo:
        escanear(codigo)
    assert rechazo.value.motivo == "ANULADO"
    assert estados() == ["VIGENTE"]


def test_la_baja_de_otro_plantel_no_cierra_la_puerta():
    codigo = abrir(ingreso()).json()["token"]
    vigencia.anotar_cuenta(CUENTA, OTRO_PLANTEL, datetime.now(UTC))
    assert escanear(codigo).estado == "USADO"


def test_la_baja_del_plantel_cierra_la_puerta_aunque_la_fila_siga_vigente():
    codigo = abrir(ingreso()).json()["token"]
    vigencia.anotar_cuenta(CUENTA, PLANTEL, datetime.now(UTC))
    with pytest.raises(PaseVencido) as rechazo:
        escanear(codigo)
    assert rechazo.value.motivo == "ANULADO"
    assert estados() == ["VIGENTE"]


def test_un_estatico_sin_emisor_no_parece_alterado_y_se_puede_reemitir(caplog):
    viejo = estatico().json()["token"]
    PaseQR.objects.update(emisor_id=None, acceso_emitido_en=None)
    with pytest.raises(PaseVencido) as rechazo:
        escanear(viejo)
    assert rechazo.value.motivo == "ANULADO" and "Firma inválida" not in caplog.text
    import importlib

    from django.apps import apps

    anular = importlib.import_module("retiros.migrations.0003_anular_pases_sin_emisor").anular_pases_sin_emisor
    anular(apps, None)
    assert estados() == ["ANULADO"]
    nuevo = estatico(ingreso(hace=60))
    assert nuevo.status_code == 201 and nuevo.json()["token"] != viejo
    escanear(nuevo.json()["token"])


def test_borrar_en_la_base_el_dia_usado_del_anulado_impide_reemitir(recibir):
    escanear(estatico(ingreso()).json()["token"])
    recibir(bloqueo())
    PaseQR.objects.update(ultimo_dia_consumido=None)
    assert estatico(ingreso(hace=60)).status_code == 409


# --- Filas alteradas en la base ---


@pytest.mark.parametrize("cambio", [{"expira_en": local("23:00")}, {"acceso_emitido_en": local("23:00")}])
def test_un_pase_alterado_no_se_firma_pero_su_sesion_se_cierra(cambio, recibir, caplog):
    codigo = abrir(ingreso()).json()["token"]
    PaseQR.objects.update(**cambio)
    antes = PaseQR.objects.values().get()
    assert recibir(bloqueo()) == []
    assert PaseQR.objects.values().get() == antes and not firma_valida(PaseQR.objects.get())
    assert SesionSalida.objects.get().estado == "ANULADA"
    assert "Firma inválida" in caplog.text and codigo not in caplog.text


# --- Lo mal formado se aparta y el proceso sigue ---


@pytest.mark.parametrize(
    "malo",
    [
        b"no es json", b"[1]", b"{}", {"tipo": ["cuenta.bloqueada"]}, {"tipo": "otro.tipo", "usuario_id": CUENTA},
        bloqueo(None), bloqueo(str(CUENTA)), bloqueo(True), bloqueo(0), bloqueo(-1), bloqueo(10**30),
        bloqueo(ocurrido_en=None), bloqueo(ocurrido_en="ayer"), bloqueo(ocurrido_en=5),
        bloqueo(ocurrido_en="2026-12-28T10:00:00"),
        baja(institucion_id=None), baja(institucion_id="1"), baja(None),
        revocada(None), revocada("100"), revocada([100]), revocada(institucion_id=None),
        bloqueo(None, _reintentos="x"),
    ],
)
def test_lo_mal_formado_se_aparta_y_el_siguiente_se_atiende(malo, recibir):
    abrir(ingreso())
    assert len(recibir(malo)) == 1 and estados() == ["VIGENTE"]
    assert len(recibir(malo, bloqueo())) == 1 and estados() == ["ANULADO"]


# --- Caídas ---


@pytest.mark.parametrize("falla", ["redis", "base", "turno"])
def test_una_caida_no_pierde_el_aviso(falla, recibir, monkeypatch, redis_falso):
    from retiros.emision import ConflictoPase

    abrir(ingreso())
    error = {"redis": redis.ConnectionError(), "base": OperationalError(), "turno": ConflictoPase()}[falla]
    modulo, nombre = {
        "redis": (redis_falso, "set"), "base": (revocaciones, "_anular"), "turno": (revocaciones, "tomar_turno"),
    }[falla]
    original, esperas = getattr(modulo, nombre), []

    def intermitente(*args, **opciones):
        # Más caídas que los 3 reintentos de `consumir`.
        if len(esperas) < 6:
            raise error
        return original(*args, **opciones)

    monkeypatch.setattr(modulo, nombre, intermitente)
    monkeypatch.setattr(consumir_revocaciones.time, "sleep", esperas.append)
    assert recibir(bloqueo()) == []
    assert len(esperas) == 6 and estados() == ["ANULADO"]


def test_si_no_se_puede_mirar_la_marca_no_se_emite(redis_falso, monkeypatch):
    def caido(clave):
        raise redis.ConnectionError

    monkeypatch.setattr(redis_falso, "get", caido)
    assert abrir().status_code == 503
    assert not PaseQR.objects.exists()


def test_un_access_sin_cuenta_numerica_no_emite():
    assert abrir(cliente(sub="abc")).status_code == 401
    assert not PaseQR.objects.exists()


def test_el_access_de_reautenticacion_tambien_queda_ligado(recibir):
    emitido = int(time.time()) - 200
    abrir(cliente(iat=emitido, exp=emitido + 300, step_up=True))
    assert PaseQR.objects.get().acceso_emitido_en == datetime.fromtimestamp(emitido, UTC)
    recibir(bloqueo(hace=100))
    assert estados() == ["ANULADO"]
