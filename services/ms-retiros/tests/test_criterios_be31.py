"""Criterios de aceptación de BE-3.1 (#31), por HTTP y con el reloj del servidor controlado."""
import json
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.db import IntegrityError, connection, transaction

from retiros import tokens
from retiros.firma import firma_valida
from retiros.models import PaseEstudiante, PaseQR, Retiro, SesionSalida
from tests.conftest import (
    DEL_FIJO,
    DEL_PADRE,
    ESTUDIANTE,
    FIJO,
    PLANTEL,
    TEMPORAL,
    abrir,
    cliente,
    estatico,
    instante,
    local,
    rotar,
)

pytestmark = pytest.mark.django_db

UN_SEGUNDO = timedelta(seconds=1)


def dato(respuesta, codigo=201):
    assert respuesta.status_code == codigo, respuesta.json()
    return respuesta.json()


# --- Las tablas, y SesionSalida es la sesión del QR ---


def test_existen_las_tablas_del_er():
    tablas = {t for t in connection.introspection.table_names() if t.startswith("retiros_")}
    assert tablas == {
        "retiros_sesionsalida",
        "retiros_paseqr",
        "retiros_paseestudiante",
        "retiros_retiro",
        "retiros_evidenciahuerfana",
        "retiros_avisopendiente",
    }


def test_sesion_salida_no_guarda_puerta_ni_jornada():
    assert {c.name for c in SesionSalida._meta.fields} == {
        "id", "institucion_id", "cuidador_id", "inicia_en", "expira_en", "rotacion_actual", "estado",
        "modalidad",
    }


def test_retiro_un_solo_retiro_por_pase_y_por_dia_local(reloj):
    abrir(), abrir()
    uno, otro = PaseQR.objects.order_by("pk")
    datos = {"institucion_id": PLANTEL, "guardia_perfil_id": 1, "puerta_id": 1, "estudiante_id": ESTUDIANTE}
    Retiro.objects.create(pase=uno, fecha_local="2027-01-11", **datos)
    # El mismo pase otro día sí: el QR estático reutiliza la fila y cada día es otra entrega.
    Retiro.objects.create(pase=uno, fecha_local="2027-01-12", **datos)
    with pytest.raises(IntegrityError), transaction.atomic():
        Retiro.objects.create(pase=uno, fecha_local="2027-01-11", **datos)
    with pytest.raises(IntegrityError), transaction.atomic():
        Retiro.objects.create(pase=otro, fecha_local="2027-01-11", **datos)
    Retiro.objects.create(pase=otro, fecha_local="2027-01-13", **datos)


# --- El QR lleva un token de `secrets`; la base, solo el hash ---


def test_el_token_sale_de_secrets(monkeypatch):
    pedidos = []
    monkeypatch.setattr(tokens.secrets, "token_urlsafe", lambda n: pedidos.append(n) or "x" * 43)
    assert tokens.nuevo_token() == "x" * 43
    assert pedidos == [32]


def test_diez_mil_tokens_distintos_de_43_caracteres():
    emitidos = {tokens.nuevo_token() for _ in range(10_000)}
    assert len(emitidos) == 10_000
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{43}", token) for token in emitidos)


def _toda_la_base() -> str:
    filas = [list(m.objects.values()) for m in (SesionSalida, PaseQR, PaseEstudiante, Retiro)]
    return json.dumps(filas, default=str)


def test_la_base_guarda_el_hash_y_nunca_el_token(reloj):
    sesion = dato(abrir())
    codigos = [sesion["token"], dato(rotar(sesion["sesion_id"]), 200)["token"], dato(estatico())["token"]]
    base = _toda_la_base()
    for token in codigos:
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
        assert token not in base
        assert PaseQR.objects.filter(hash_token=tokens.hash_token(token)).count() == 1


def test_los_logs_no_llevan_tokens_ni_claves(reloj, caplog, redis_falso):
    caplog.set_level("DEBUG")
    sesion = dato(abrir())
    codigos = [sesion["token"], dato(rotar(sesion["sesion_id"]), 200)["token"], dato(estatico())["token"]]
    dato(estatico(), 200)
    redis_falso.datos.clear()
    dato(estatico(), 409)
    assert "Sesión abierta" in caplog.text and "Código estático mostrado" in caplog.text
    prohibidos = [
        *codigos, *(tokens.hash_token(t) for t in codigos), settings.HMAC_PASES_KEY.decode(),
        settings.INTERNAL_SERVICE_TOKEN, "Bearer ",
    ]
    assert [p for p in prohibidos if p in caplog.text] == []


# --- Salida normal ---


@pytest.mark.parametrize("hora", ["06:00:00", "09:30:00", "13:00:00", "13:15:00", "13:29:59"])
def test_normal_se_abre_hasta_la_salida_mas_la_holgura(reloj, hora):
    reloj(local(hora))
    assert instante(dato(abrir())["sesion_expira_en"]) == local("13:30")


@pytest.mark.parametrize("hora", ["00:00:00", "05:59:59.999999", "13:30:00", "13:30:00.000001", "23:59:59"])
def test_normal_no_se_abre_fuera_de_su_horario(reloj, hora):
    reloj(local(hora))
    dato(abrir(), 409)
    assert not PaseQR.objects.exists() and not SesionSalida.objects.exists()


def test_normal_del_fijo(reloj, fijo_visible):
    sesion = dato(abrir(cliente("CUIDADOR_FIJO", FIJO), DEL_FIJO))
    assert instante(sesion["sesion_expira_en"]) == local("13:30")
    dato(rotar(sesion["sesion_id"], cliente("CUIDADOR_FIJO", FIJO)), 200)


def test_abrir_temprano_no_la_vence_a_los_20_minutos(reloj):
    reloj(local("06:00"))
    sesion = dato(abrir())
    for hora in ("06:20:01", "09:00:00", "13:29:59"):
        reloj(local(hora))
        dato(rotar(sesion["sesion_id"]), 200)
    reloj(local("13:30:00"))
    dato(rotar(sesion["sesion_id"]), 409)


def test_la_hora_especial_del_estudiante_y_la_holgura_del_plantel_mandan(reloj, red):
    red.estudiante["hora_salida_especial"] = "11:00:00"
    red.plantel["holgura_minutos"] = 45
    reloj(local("11:00"))
    assert instante(dato(abrir())["sesion_expira_en"]) == local("11:45")
    reloj(local("11:44:59"))
    assert instante(dato(abrir())["sesion_expira_en"]) == local("11:45")
    reloj(local("11:45"))
    dato(abrir(), 409)


def test_usa_la_zona_del_plantel_y_no_la_del_servidor(reloj, red):
    # Galápagos va una hora detrás de Guayaquil, que es la zona configurada en Django.
    galapagos = ZoneInfo("Pacific/Galapagos")
    red.plantel["zona_horaria"] = "Pacific/Galapagos"
    reloj(local("06:30"))
    dato(abrir(), 409)
    reloj(local("06:00", zona=galapagos))
    assert instante(dato(abrir())["sesion_expira_en"]) == local("13:30", zona=galapagos)


def test_la_hora_de_apertura_es_la_del_plantel(reloj, red):
    red.plantel["hora_apertura_qr"] = "07:00:00"
    reloj(local("06:30"))
    dato(abrir(), 409)
    reloj(local("07:00"))
    assert instante(dato(abrir())["sesion_expira_en"]) == local("13:30")


def test_la_anticipada_dura_lo_que_configuro_el_plantel(reloj, red):
    red.plantel["duracion_anticipada_minutos"] = 25
    inicio = local("08:00")
    reloj(inicio)
    sesion = dato(abrir(modalidad="ANTICIPADA"))
    assert instante(sesion["sesion_expira_en"]) == inicio + timedelta(minutes=25)
    assert SesionSalida.objects.get().modalidad == "ANTICIPADA"


def test_cambiar_la_modalidad_rompe_la_firma(reloj):
    abrir()
    assert firma_valida(PaseQR.objects.get())
    SesionSalida.objects.update(modalidad="ANTICIPADA")
    assert not firma_valida(PaseQR.objects.get())


def test_de_noche_el_dia_es_el_local_aunque_en_utc_sea_el_siguiente(reloj, red):
    red.curso["hora_salida"] = "21:00:00"
    reloj(local("20:00"))  # 01:00 UTC del día 12
    assert instante(dato(abrir())["sesion_expira_en"]) == local("21:30")


# --- Salida anticipada ---


@pytest.mark.parametrize("hora", ["08:00:00", "12:59:59"])
def test_anticipada_dura_20_minutos_y_rota_cada_30_segundos(reloj, hora):
    inicio = local(hora)
    reloj(inicio)
    sesion = dato(abrir(modalidad="ANTICIPADA"))
    assert instante(sesion["sesion_expira_en"]) == inicio + timedelta(minutes=20)
    assert instante(sesion["expira_en"]) == inicio + timedelta(seconds=30)
    reloj(inicio + timedelta(seconds=30))
    siguiente = dato(rotar(sesion["sesion_id"]), 200)
    assert siguiente["token"] != sesion["token"]
    assert siguiente["sesion_expira_en"] == sesion["sesion_expira_en"]
    reloj(inicio + timedelta(minutes=20))
    dato(rotar(sesion["sesion_id"]), 409)


@pytest.mark.parametrize("hora", ["13:00:00", "13:10:00"])
def test_anticipada_no_se_genera_desde_la_hora_de_salida(reloj, hora):
    reloj(local(hora))
    dato(abrir(modalidad="ANTICIPADA"), 409)
    assert not PaseQR.objects.exists()


# --- El dinámico rota cada 30 segundos ---


def test_cada_rotacion_es_un_token_nuevo_y_solo_vive_el_ultimo(reloj):
    # Con el reloj congelado: el token no depende de la hora.
    sesion = dato(abrir())
    codigos = [sesion, *(dato(rotar(sesion["sesion_id"]), 200) for _ in range(3))]
    assert len({c["token"] for c in codigos}) == 4
    assert [c["numero_rotacion"] for c in codigos] == [1, 2, 3, 4]
    assert {c["expira_en"] for c in codigos} == {sesion["expira_en"]}
    assert instante(sesion["expira_en"]) == local("12:00:30")
    estados = list(PaseQR.objects.order_by("numero_rotacion").values_list("estado", flat=True))
    assert estados == ["EXPIRADO", "EXPIRADO", "EXPIRADO", "VIGENTE"]


def test_el_ultimo_codigo_no_pasa_del_fin_de_la_sesion(reloj):
    sesion = dato(abrir())
    reloj(local("13:29:50"))
    assert instante(dato(rotar(sesion["sesion_id"]), 200)["expira_en"]) == local("13:30")


def test_abrir_de_nuevo_cierra_la_sesion_anterior(reloj):
    primera = dato(abrir())
    segunda = dato(abrir(modalidad="ANTICIPADA"))
    assert SesionSalida.objects.get(pk=primera["sesion_id"]).estado == "ANULADA"
    assert PaseQR.objects.get(estado="VIGENTE").sesion_id == segunda["sesion_id"]
    dato(rotar(primera["sesion_id"]), 409)
    dato(rotar(segunda["sesion_id"]), 200)


# --- Temporal: el mismo código cada día del rango ---


def test_temporal_mismo_codigo_cada_dia_hasta_la_salida_mas_la_holgura(reloj):
    primero = dato(estatico())
    assert instante(primero["expira_en"]) == local("13:30", "2027-01-13")
    for dia in ("2027-01-11", "2027-01-12", "2027-01-13"):
        reloj(local("07:00", dia))
        otra_vez = dato(estatico(), 200)
        assert (otra_vez["token"], otra_vez["pase_id"]) == (primero["token"], primero["pase_id"])
        assert instante(otra_vez["vence_hoy_en"]) == local("13:30", dia)
    assert PaseQR.objects.count() == 1
    pase = PaseQR.objects.get()
    assert (pase.tipo, pase.sesion_id, pase.ultimo_dia_consumido) == ("ESTATICO", None, None)
    reloj(local("13:30", "2027-01-13"))
    dato(estatico(), 409)


def test_temporal_se_puede_compartir_antes_de_su_primer_dia(reloj):
    reloj(local("20:00", "2027-01-10"))  # En UTC ya es 11: el día que cuenta es el local.
    codigo = dato(estatico())
    assert (codigo["vence_hoy_en"], codigo["fecha_inicio"], codigo["fecha_fin"]) == (None, "2027-01-11", "2027-01-13")


def test_temporal_ya_terminado_no_se_emite(reloj):
    reloj(local("13:30", "2027-01-13"))
    dato(estatico(), 409)
    assert not PaseQR.objects.exists()


def test_copia_cifrada_en_redis_y_vence_con_el_pase(reloj, redis_falso):
    token = dato(estatico())["token"]
    ((clave, cifrado),) = redis_falso.datos.items()
    assert token.encode() not in cifrado and tokens.descifrar(cifrado) == token
    assert redis_falso.plazos[clave] == (local("13:30", "2027-01-13") - local("12:00")).total_seconds()


@pytest.mark.parametrize("copia", [None, b"basura", "de otro pase"])
def test_sin_copia_valida_no_se_inventa_otro_codigo(reloj, redis_falso, copia):
    dato(estatico())
    (clave,) = redis_falso.datos
    redis_falso.datos[clave] = tokens.cifrar(tokens.nuevo_token()) if copia == "de otro pase" else copia
    antes = PaseQR.objects.values().get()
    dato(estatico(), 409)
    # El código ya compartido sigue valiendo.
    assert PaseQR.objects.values().get() == antes and antes["estado"] == "VIGENTE"


def test_la_base_impide_dos_estaticos_vivos_del_mismo_temporal(reloj):
    dato(estatico())
    pase = PaseQR.objects.get()
    pase.pk, pase.hash_token = None, "0" * 64
    with pytest.raises(IntegrityError), transaction.atomic():
        pase.save(force_insert=True)


# --- La clave HMAC no sale del servidor ---


def test_ninguna_respuesta_lleva_la_clave_la_firma_ni_el_hash(reloj):
    sesion = abrir()
    respuestas = [sesion, rotar(sesion.json()["sesion_id"]), estatico(), estatico(), cliente().get("/schema/")]
    texto = " ".join(r.content.decode() for r in respuestas)
    for pase in PaseQR.objects.all():
        assert re.fullmatch(r"[0-9a-f]{64}", pase.firma_hmac)
        assert pase.firma_hmac not in texto and pase.hash_token not in texto
    assert settings.HMAC_PASES_KEY.decode() not in texto + _toda_la_base()


def test_las_respuestas_con_codigo_no_se_guardan_en_cache(reloj):
    assert abrir()["Cache-Control"] == "no-store"
    assert estatico()["Cache-Control"] == "no-store"


def test_el_pase_lleva_al_estudiante_con_su_autorizacion(reloj):
    dato(abrir()), dato(estatico())
    filas = PaseEstudiante.objects.order_by("pk").values_list("institucion_id", "estudiante_id", "autorizacion_id")
    assert list(filas) == [(PLANTEL, ESTUDIANTE, DEL_PADRE), (PLANTEL, ESTUDIANTE, TEMPORAL)]
