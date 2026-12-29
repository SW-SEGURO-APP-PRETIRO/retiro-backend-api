"""Escaneos y revocaciones simultáneos contra SQL Server y Redis reales. Con SQLite se omiten: no demuestra nada.

Cómo correrlas: README, sección «Pruebas».
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pika
import pytest
import redis
from django.conf import settings
from django.db import connection

from retiros import antirrepeticion, emision, vigencia
from retiros.consumo import PaseConsumido, PaseInvalido, PaseVencido
from retiros.firma import firma_valida
from retiros.management.commands.consumir_revocaciones import Command
from retiros.models import PaseQR, SesionSalida
from retiros.revocaciones import atender
from shared import event_bus
from tests.conftest import DEL_PADRE, DEL_PADRE_HERMANO, abrir, escanear, estatico, local, rotar
from tests.test_criterios_be33 import baja, bloqueo, grupal, ingreso, revocada

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        "mssql" not in settings.DATABASES["default"]["ENGINE"], reason="Necesita tests.settings_sqlserver."
    ),
]


@pytest.fixture(autouse=True)
def redis_real(redis_falso, reloj, monkeypatch):
    """Va después de `redis_falso`, que se queda para el JWT y la copia del estático."""
    cliente = redis.Redis.from_url(settings.PRUEBAS_REDIS_URL)
    cliente.flushdb()
    monkeypatch.setattr(antirrepeticion, "_redis", cliente)
    monkeypatch.setattr(vigencia, "_redis", cliente)
    return cliente


def a_la_vez(*tareas) -> list:
    """Suelta todas juntas y devuelve el resultado o la excepción de cada una."""
    salida = threading.Barrier(len(tareas))

    def correr(tarea):
        try:
            connection.ensure_connection()
            salida.wait(timeout=60)
            return tarea()
        except Exception as error:  # noqa: BLE001 - se comprueba en cada prueba
            return error
        finally:
            connection.close()

    with ThreadPoolExecutor(len(tareas)) as hilos:
        return list(hilos.map(correr, tareas))


@pytest.mark.parametrize("emitir", [abrir, estatico])
@pytest.mark.parametrize("ronda", range(5))
def test_de_veinte_escaneos_simultaneos_gana_uno(emitir, ronda, bus):
    codigo = emitir().json()["token"]
    resultados = a_la_vez(*[lambda: escanear(codigo)] * 20)
    assert sum(isinstance(r, PaseQR) for r in resultados) == 1, resultados
    assert sum(isinstance(r, PaseConsumido) for r in resultados) == 19, resultados
    assert firma_valida(PaseQR.objects.get())
    # Cada umbral avisa una sola vez, aunque los 19 rechazos lleguen juntos.
    assert sorted(len(a["destinos"]) for a in bus.alertas) == [1, 2]


@pytest.mark.parametrize("ronda", range(10))
def test_consumir_y_rotar_a_la_vez_no_deja_dos_codigos(ronda):
    """O gana el escaneo y la sesión se cierra, o gana la rotación y el código viejo no sirve."""
    sesion = abrir().json()
    consumo, rotacion = a_la_vez(lambda: escanear(sesion["token"]), lambda: rotar(sesion["sesion_id"]))
    if isinstance(consumo, PaseQR):
        assert rotacion.status_code == 409
        assert SesionSalida.objects.get().estado == "ANULADA"
        assert not PaseQR.objects.filter(estado="VIGENTE").exists()
    else:
        assert isinstance(consumo, PaseVencido), consumo
        assert rotacion.status_code == 200
        assert not PaseQR.objects.filter(estado="USADO").exists()


def test_vaciar_redis_no_revive_el_pase(redis_real):
    codigo = abrir().json()["token"]
    escanear(codigo)
    redis_real.flushdb()
    with pytest.raises(PaseConsumido):
        escanear(codigo)


def test_la_fila_repuesta_con_su_firma_se_detecta():
    codigo = estatico().json()["token"]
    antes = PaseQR.objects.values().get()
    escanear(codigo)
    antes.pop("id")
    PaseQR.objects.update(**antes)
    with pytest.raises(PaseInvalido):
        escanear(codigo)


def test_el_estatico_vuelve_a_servir_al_dia_siguiente(reloj):
    codigo = estatico().json()["token"]
    escanear(codigo)
    reloj(local("12:30", "2027-01-12"))
    escanear(codigo)
    with pytest.raises(PaseConsumido):
        escanear(codigo)


# --- Revocaciones (BE-3.3) ---


def sin_vivos() -> bool:
    vivos = PaseQR.objects.filter(estado="VIGENTE").exists() or SesionSalida.objects.filter(estado="VIGENTE").exists()
    return not vivos and all(firma_valida(pase) for pase in PaseQR.objects.all())


@pytest.mark.parametrize("ronda", range(5))
@pytest.mark.parametrize("aviso", [bloqueo, revocada])
def test_revocar_y_rotar_a_la_vez_no_deja_un_codigo_vivo(aviso, ronda):
    viejo = ingreso()
    sesion_id = grupal(viejo).json()["sesion_id"]
    # Varias rotaciones: la revocación cae en medio de alguna.
    atendido, *rotaciones = a_la_vez(lambda: atender(aviso()), *[lambda: rotar(sesion_id, ingreso())] * 4)
    assert atendido is None, atendido
    assert {r.status_code for r in rotaciones} <= {200, 401, 403, 409}, rotaciones
    assert sin_vivos()


@pytest.mark.parametrize("ronda", range(5))
@pytest.mark.parametrize(
    "emitir, aviso", [(estatico, bloqueo), (estatico, baja), (grupal, bloqueo), (grupal, revocada)]
)
def test_revocar_y_emitir_a_la_vez_no_deja_un_pase_vivo(emitir, aviso, ronda):
    atendido, *emisiones = a_la_vez(lambda: atender(aviso()), *[lambda: emitir(ingreso())] * 4)
    assert atendido is None, atendido
    assert {r.status_code for r in emisiones} <= {200, 201, 401, 403}, emisiones
    assert sin_vivos()


@pytest.mark.parametrize("emitir, aviso", [(estatico, bloqueo), (estatico, baja), (grupal, revocada)])
def test_la_revocacion_espera_a_la_emision_que_ya_paso_la_comprobacion(emitir, aviso, monkeypatch):
    """El peor momento: la emisión ya miró la marca y aún no guarda el pase. Sin el turno, quedaría vivo."""
    original, comprobado = emision._crear_pase, threading.Event()

    def crear_despacio(*args, **datos):
        comprobado.set()
        time.sleep(1)
        return original(*args, **datos)

    def revocar():
        assert comprobado.wait(timeout=30)
        return atender(aviso())

    monkeypatch.setattr(emision, "_crear_pase", crear_despacio)
    emitido, atendido = a_la_vez(lambda: emitir(ingreso()), revocar)
    assert atendido is None, atendido
    assert emitido.status_code == 201
    assert sin_vivos()


@pytest.mark.parametrize("ronda", range(5))
@pytest.mark.parametrize("emitir", [grupal, estatico])
def test_revocar_y_escanear_a_la_vez(emitir, ronda):
    """O sale antes de la revocación, o el código ya no sirve. Nunca queda vivo ni se pierde el consumo."""
    codigo = emitir(ingreso()).json()["token"]
    atendido, escaneo = a_la_vez(lambda: atender(bloqueo()), lambda: escanear(codigo))
    assert atendido is None, atendido
    assert isinstance(escaneo, (PaseQR, PaseVencido)), escaneo
    assert sin_vivos()
    pase = PaseQR.objects.get()
    assert (pase.usado_en or pase.ultimo_dia_consumido) if isinstance(escaneo, PaseQR) else pase.estado == "ANULADO"


@pytest.mark.parametrize("ronda", range(10))
def test_abrir_grupos_en_distinto_orden_no_se_bloquea(ronda):
    ordenes = [(DEL_PADRE, DEL_PADRE_HERMANO), (DEL_PADRE_HERMANO, DEL_PADRE)] * 3
    respuestas = a_la_vez(*[lambda ids=ids: abrir(ingreso(), *ids) for ids in ordenes])
    assert [getattr(r, "status_code", r) for r in respuestas] == [201] * 6
    assert PaseQR.objects.filter(estado="VIGENTE").count() == 1


def test_el_consumidor_con_un_rabbitmq_real(settings):
    """Los avisos entran por la cola: el mal formado va a la DLQ, el repetido no estorba y el bloqueo anula."""
    if not settings.PRUEBAS_RABBITMQ_URL:
        pytest.skip("Necesita PRUEBAS_RABBITMQ_URL.")
    settings.RABBITMQ_URL = settings.PRUEBAS_RABBITMQ_URL
    cola = event_bus.COLA_REVOCACIONES_RETIROS
    conexion = pika.BlockingConnection(pika.URLParameters(settings.RABBITMQ_URL))
    canal = conexion.channel()
    for nombre in (cola, f"{cola}.dlq"):
        canal.queue_declare(queue=nombre, durable=True)
        canal.queue_purge(nombre)
    grupal(ingreso()), estatico(ingreso())
    for aviso in (bloqueo("500"), revocada(), revocada(), bloqueo(), bloqueo()):
        event_bus.publicar(cola, aviso)
    threading.Thread(target=Command().handle, daemon=True).start()
    limite = time.monotonic() + 20
    # El mal formado se reintenta detrás de los demás: cuando llega a la DLQ, todos se atendieron.
    while (apartado := canal.basic_get(f"{cola}.dlq", auto_ack=True))[0] is None and time.monotonic() < limite:
        time.sleep(0.2)
    assert json.loads(apartado[2])["usuario_id"] == "500"
    assert canal.basic_get(cola, auto_ack=True)[0] is None
    assert list(PaseQR.objects.values_list("estado", flat=True)) == ["ANULADO", "ANULADO"]
    assert sin_vivos()
    conexion.close()
