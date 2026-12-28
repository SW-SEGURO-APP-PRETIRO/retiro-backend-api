"""Criterios de aceptación de BE-3.2 (#32) y ataques al consumo, con el reloj del servidor controlado."""
import hashlib
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
import redis

from retiros import antirrepeticion, avisos
from retiros.consumo import AutorizacionNegada, PaseConsumido, PaseInvalido, PaseVencido, PuertaEquivocada
from retiros.firma import firma_valida
from retiros.models import PaseEstudiante, PaseQR, Retiro, SesionSalida
from retiros.puertos import ServicioNoDisponible
from tests.conftest import (
    DEL_PADRE,
    ESTUDIANTE,
    OTRA_PUERTA,
    OTRO_PLANTEL,
    PLANTEL,
    PUERTA,
    TEMPORAL,
    abrir,
    escanear,
    estatico,
    local,
    rotar,
)

pytestmark = pytest.mark.django_db

DIA_1, DIA_2, DIA_3, DIA_4 = "2027-01-11", "2027-01-12", "2027-01-13", "2027-01-14"
INVENTADO = "A" * 43


@pytest.fixture(autouse=True)
def mediodia(reloj):
    """Todas empiezan a las 12:00 del primer día del temporal."""


def dinamico(**extra) -> str:
    return abrir(**extra).json()["token"]


def temporal() -> str:
    return estatico().json()["token"]


def sin_consumir() -> bool:
    return not PaseQR.objects.filter(estado="USADO").exists() and not PaseQR.objects.exclude(
        ultimo_dia_consumido=None
    ).exists()


# --- El primer escaneo válido consume ---


def test_el_dinamico_sirve_una_sola_vez():
    codigo = dinamico()
    pase = escanear(codigo)
    assert list(pase.estudiantes.values_list("estudiante_id", "autorizacion_id")) == [(ESTUDIANTE, DEL_PADRE)]
    guardado = PaseQR.objects.get()
    assert (guardado.estado, guardado.usado_en) == ("USADO", local("12:00"))
    assert firma_valida(guardado)
    for _ in range(2):
        with pytest.raises(PaseConsumido):
            escanear(codigo)


def test_consumir_no_registra_el_retiro():
    escanear(dinamico())
    assert not Retiro.objects.exists()


def test_consumir_cierra_la_sesion_y_no_se_puede_rotar():
    sesion = abrir().json()
    escanear(sesion["token"])
    assert SesionSalida.objects.get().estado == "ANULADA"
    assert rotar(sesion["sesion_id"]).status_code == 409


# --- El estático se consume por día ---


def test_el_estatico_vuelve_a_servir_al_dia_siguiente(reloj):
    codigo = temporal()
    for dia in (DIA_1, DIA_2, DIA_3):
        reloj(local("12:30", dia))
        escanear(codigo)
        pase = PaseQR.objects.get()
        assert (pase.estado, pase.ultimo_dia_consumido.isoformat()) == ("VIGENTE", dia)
        assert firma_valida(pase)
        with pytest.raises(PaseConsumido):
            escanear(codigo)
    reloj(local("12:30", DIA_4))
    with pytest.raises(PaseVencido):
        escanear(codigo)


def test_el_estatico_se_puede_saltar_un_dia(reloj):
    codigo = temporal()
    reloj(local("12:30", DIA_3))
    escanear(codigo)


def test_el_dia_es_el_del_plantel_y_no_el_de_utc(red, reloj):
    """A las 20:00 de Ecuador ya es el día siguiente en UTC."""
    red.curso["hora_salida"] = "20:30:00"
    codigo = temporal()
    reloj(local("12:30"))
    escanear(codigo)
    reloj(local("20:00"))
    with pytest.raises(PaseConsumido):
        escanear(codigo)
    reloj(local("00:30", DIA_2))
    escanear(codigo)


@pytest.mark.parametrize(
    "curso, especial, holgura, limite",
    [
        ("13:00:00", None, 30, "13:30"),
        ("12:15:00", None, 15, "12:30"),
        ("17:40:00", None, 45, "18:25"),
        # La hora especial del estudiante manda sobre la de su curso, sea antes o después.
        ("13:00:00", "15:10:00", 20, "15:30"),
        ("18:00:00", "12:30:00", 45, "13:15"),
    ],
)
@pytest.mark.parametrize("dia", [DIA_1, DIA_2, DIA_3])
def test_el_estatico_tiene_limite_cada_dia(curso, especial, holgura, limite, dia, red, reloj):
    """Hora de salida más holgura, como las configuró cada colegio; no solo el último día."""
    red.curso["hora_salida"], red.plantel["holgura_minutos"] = curso, holgura
    red.estudiante["hora_salida_especial"] = especial
    codigo = temporal()
    reloj(local(limite, dia))
    with pytest.raises(PaseVencido):
        escanear(codigo)
    reloj(local(limite, dia) - timedelta(seconds=1))
    escanear(codigo)


@pytest.mark.parametrize("zona", ["America/Guayaquil", "Pacific/Galapagos", "Europe/Madrid"])
def test_el_limite_usa_la_zona_del_plantel(zona, red, reloj):
    red.plantel["zona_horaria"] = zona
    zona = ZoneInfo(zona)
    reloj(local("08:00", DIA_1, zona))
    codigo = temporal()
    reloj(local("13:30", DIA_2, zona))
    with pytest.raises(PaseVencido):
        escanear(codigo)
    reloj(local("13:29:59", DIA_2, zona))
    escanear(codigo)


def test_el_limite_diario_es_el_firmado_aunque_el_colegio_cambie_la_hora(red, reloj):
    codigo = temporal()
    red.curso["hora_salida"], red.plantel["holgura_minutos"] = "18:00:00", 45
    reloj(local("14:00"))
    with pytest.raises(PaseVencido):
        escanear(codigo)


@pytest.mark.parametrize("hora", ["12:30", "13:30", "18:00"])
def test_el_estatico_no_sirve_antes_de_su_primer_dia(hora, reloj, bus):
    """El motivo es la fecha también pasada la hora límite: mañana sí sirve, no está vencido."""
    reloj(local(hora, "2027-01-10"))
    codigo = temporal()
    with pytest.raises(AutorizacionNegada, match="no es para hoy"):
        escanear(codigo)
    assert sin_consumir()
    assert bus.auditoria[0]["detalle"]["motivo"] == "FUERA_DE_RANGO"
    reloj(local("12:30", DIA_1))
    escanear(codigo)


# --- Vencido, repetido y alterado se rechazan ---


def test_el_dinamico_vence_a_los_30_segundos(reloj):
    codigo = dinamico()
    reloj(local("12:00:30"))
    with pytest.raises(PaseVencido):
        escanear(codigo)
    reloj(local("12:00:29"))
    escanear(codigo)


def test_una_rotacion_anterior_no_sirve_y_la_actual_si():
    sesion = abrir().json()
    actual = rotar(sesion["sesion_id"]).json()["token"]
    with pytest.raises(PaseVencido):
        escanear(sesion["token"])
    escanear(actual)


@pytest.mark.parametrize("estado", ["ANULADA", "EXPIRADA"])
def test_con_la_sesion_cerrada_su_codigo_no_sirve(estado, bus):
    """Aunque solo se cambie la sesión en la base y el pase siga vigente y bien firmado."""
    codigo = dinamico()
    SesionSalida.objects.update(estado=estado)
    with pytest.raises(PaseVencido):
        escanear(codigo)
    assert sin_consumir()
    assert bus.auditoria[0]["detalle"]["motivo"] == "SESION_CERRADA"
    assert not bus.alertas


def test_consumido_y_ademas_vencido_es_repetido(reloj):
    codigo = dinamico()
    escanear(codigo)
    reloj(local("15:00"))
    with pytest.raises(PaseConsumido):
        escanear(codigo)


@pytest.mark.parametrize(
    "codigo",
    ["", "x", "x" * 10_000, "https://ejemplo.com/qr", "' OR 1=1--", INVENTADO, "ñ" * 43, INVENTADO + "\n", None, 7],
)
def test_un_codigo_inventado_no_sirve(codigo):
    dinamico()
    with pytest.raises(PaseInvalido):
        escanear(codigo)
    assert sin_consumir()


def test_cambiar_un_caracter_o_derivar_del_anterior_no_sirve():
    codigo = dinamico()
    otro = ("B" if codigo[0] == "A" else "A") + codigo[1:]
    for falso in (otro, codigo.swapcase(), hashlib.sha256(codigo.encode()).hexdigest()[:43]):
        with pytest.raises(PaseInvalido):
            escanear(falso)
    escanear(codigo)


ALTERACIONES = {
    "alargar": lambda: PaseQR.objects.update(expira_en=local("23:00")),
    "cambiar de cuidador": lambda: PaseQR.objects.update(cuidador_id=52),
    "cambiar de estudiante": lambda: PaseEstudiante.objects.update(estudiante_id=6),
    "agregar un estudiante": lambda: PaseEstudiante.objects.create(
        institucion_id=PLANTEL, pase=PaseQR.objects.get(), estudiante_id=6, autorizacion_id=DEL_PADRE
    ),
}


@pytest.mark.parametrize("alterar", ALTERACIONES.values(), ids=ALTERACIONES)
def test_un_pase_alterado_se_rechaza_no_se_vuelve_a_firmar_y_avisa_enseguida(alterar, bus):
    codigo = dinamico()
    alterar()
    antes = PaseQR.objects.values().get()
    with pytest.raises(PaseInvalido):
        escanear(codigo)
    assert PaseQR.objects.values().get() == antes
    (alerta,) = bus.alertas
    assert alerta["destinos"] == ["ADMIN_ESCOLAR", "ADMIN_SISTEMA"]
    (evento,) = bus.auditoria
    assert (evento["tipo"], evento["categoria"]) == ("qr.firma_invalida", "TECNICA")


def test_poner_disponible_por_sql_un_pase_usado_no_lo_revive():
    codigo = dinamico()
    escanear(codigo)
    PaseQR.objects.update(estado="VIGENTE", usado_en=None)
    with pytest.raises(PaseInvalido):
        escanear(codigo)


def test_reponer_la_fila_anterior_con_su_firma_no_revive_el_pase(bus):
    """La firma es correcta: lo delata la marca de Redis."""
    codigo = temporal()
    antes = PaseQR.objects.values().get()
    escanear(codigo)
    PaseQR.objects.filter(pk=antes.pop("id")).update(**antes)
    assert firma_valida(PaseQR.objects.get())
    with pytest.raises(PaseInvalido):
        escanear(codigo)
    assert bus.auditoria[0]["detalle"]["motivo"] == "FILA_RESTAURADA"


def test_un_codigo_de_otro_plantel_es_igual_a_uno_que_no_existe():
    codigo = dinamico()
    mensajes = set()
    for texto in (codigo, INVENTADO):
        with pytest.raises(PaseInvalido) as error:
            escanear(texto, institucion_id=OTRO_PLANTEL)
        mensajes.add(str(error.value))
    assert len(mensajes) == 1
    escanear(codigo)


def test_despues_de_muchos_rechazos_el_guardia_sigue_escaneando():
    for _ in range(8):
        with pytest.raises(PaseInvalido):
            escanear(INVENTADO)
    escanear(dinamico())


# --- Redis y las dependencias ---


@pytest.mark.parametrize("emitir", [dinamico, temporal])
def test_si_redis_pierde_los_datos_un_pase_usado_no_revive(emitir, redis_falso):
    codigo = emitir()
    escanear(codigo)
    redis_falso.datos.clear()
    with pytest.raises(PaseConsumido):
        escanear(codigo)


@pytest.mark.parametrize("caido", ["redis", "ms-cuidadores", "ms-instituciones"])
def test_sin_una_dependencia_se_niega_y_no_se_consume(caido, red, redis_falso):
    codigo = dinamico()
    if caido == "redis":
        redis_falso.caido = True
    else:
        red.caidos.add(caido)
    with pytest.raises(ServicioNoDisponible):
        escanear(codigo)
    assert sin_consumir()
    assert SesionSalida.objects.get().estado == "VIGENTE"
    red.caidos.clear()
    redis_falso.caido = False
    escanear(codigo)


def test_si_redis_cae_justo_despues_del_consumo_la_base_basta(monkeypatch):
    codigo = dinamico()

    def fallar(*_, **__):
        raise redis.ConnectionError

    monkeypatch.setattr(antirrepeticion, "marcar", fallar)
    escanear(codigo)
    with pytest.raises(PaseConsumido):
        escanear(codigo)


@pytest.mark.parametrize("emitir, vida", [(dinamico, 30), (temporal, 90 * 60)])
def test_la_marca_dura_lo_que_le_quedaba_al_codigo(emitir, vida, redis_falso):
    escanear(emitir())
    (clave,) = [k for k in redis_falso.datos if k.startswith("retiros:qr_consumido:")]
    assert redis_falso.plazos[clave] == vida


def test_una_autorizacion_revocada_no_consume_ni_cuenta(red, bus):
    codigo = dinamico()
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="NO_VIGENTE")
    for _ in range(3):
        with pytest.raises(AutorizacionNegada):
            escanear(codigo)
    assert sin_consumir()
    assert not bus.alertas


def test_una_autorizacion_que_no_es_la_del_pase_no_consume(red):
    codigo = temporal()
    red.autorizaciones[TEMPORAL]["cuidador_id"] = 99
    with pytest.raises(ServicioNoDisponible):
        escanear(codigo)
    assert sin_consumir()


# --- Puerta equivocada ---


@pytest.mark.parametrize("asignada", [OTRA_PUERTA, None])
def test_la_puerta_equivocada_no_consume_ni_cuenta(asignada, bus):
    codigo = dinamico()
    for _ in range(3):
        with pytest.raises(PuertaEquivocada):
            escanear(codigo, asignada=asignada)
    assert sin_consumir()
    assert not bus.alertas
    escanear(codigo)


# --- Alertas de 3 y 5 en 10 minutos por puerta ---


def rechazar(veces: int, codigo=INVENTADO, **donde):
    for _ in range(veces):
        with pytest.raises((PaseInvalido, PaseConsumido)):
            escanear(codigo, **donde)


def test_tres_avisan_al_colegio_y_cinco_tambien_al_administrador_del_sistema(bus):
    rechazar(2)
    assert not bus.alertas
    rechazar(1)
    assert [a["destinos"] for a in bus.alertas] == [["ADMIN_ESCOLAR"]]
    rechazar(1)
    assert len(bus.alertas) == 1
    rechazar(1)
    assert [a["destinos"] for a in bus.alertas] == [["ADMIN_ESCOLAR"], ["ADMIN_ESCOLAR", "ADMIN_SISTEMA"]]
    rechazar(3)
    assert len(bus.alertas) == 2


def test_la_alerta_lleva_lo_que_espera_ms_notificaciones(bus):
    rechazar(3)
    assert bus.alertas == [{
        "institucion_id": PLANTEL,
        "actor_id": None,
        "motivo": "3 códigos QR inválidos o repetidos en la misma puerta en los últimos 10 minutos",
        "fecha": local("12:00").isoformat(),
        "puerta_id": PUERTA,
        "destinos": ["ADMIN_ESCOLAR"],
    }]


def test_los_repetidos_cuentan(bus):
    codigo = dinamico()
    escanear(codigo)
    rechazar(3, codigo)
    assert len(bus.alertas) == 1


def test_los_vencidos_no_cuentan_pero_van_a_la_bitacora(reloj, bus):
    codigo = dinamico()
    reloj(local("12:01"))
    for _ in range(5):
        with pytest.raises(PaseVencido):
            escanear(codigo)
    assert not bus.alertas
    assert [e["detalle"]["motivo"] for e in bus.auditoria] == ["VENCIDO"] * 5


def test_la_cuenta_es_por_puerta_y_por_plantel(bus):
    rechazar(2)
    rechazar(2, puerta_id=OTRA_PUERTA, asignada=OTRA_PUERTA)
    rechazar(2, institucion_id=OTRO_PLANTEL)
    assert not bus.alertas


def test_solo_cuentan_los_ultimos_diez_minutos(reloj, bus):
    rechazar(2)
    reloj(local("12:10"))
    rechazar(2)
    assert not bus.alertas
    reloj(local("12:10") + timedelta(minutes=9, seconds=59))
    rechazar(1)
    assert len(bus.alertas) == 1


def test_sin_redis_o_sin_rabbitmq_el_rechazo_se_mantiene(redis_falso, monkeypatch, caplog):
    def fallar(*_):
        raise ConnectionError

    monkeypatch.setattr(avisos, "publicar", fallar)
    rechazar(3)
    assert "No se pudo publicar la alerta" in caplog.text
    redis_falso.caido = True
    rechazar(1)
    assert "No se pudo contar el rechazo" in caplog.text


def test_la_bitacora_no_senala_al_guardia_ni_guarda_el_codigo(bus, caplog):
    codigo = dinamico()
    escanear(codigo)
    rechazar(1, codigo)
    (evento,) = bus.auditoria
    assert (evento["tipo"], evento["categoria"], evento["resultado"]) == ("qr.rechazado", "OPERATIVA", "FALLO")
    # Con `actor_id`, ms-auditoria alertaría contra el guardia al tercer rechazo.
    assert evento["actor_id"] is None
    assert evento["detalle"]["guardia_perfil_id"] == 90
    for texto in (repr(evento), repr(bus.alertas), caplog.text):
        assert codigo not in texto and PaseQR.objects.get().hash_token not in texto
