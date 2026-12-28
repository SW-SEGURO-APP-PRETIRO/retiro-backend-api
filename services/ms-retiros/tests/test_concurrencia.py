"""Escaneos simultáneos contra SQL Server y Redis reales. Con SQLite se omiten: no demuestra nada.

Cómo correrlas: README, sección «Pruebas».
"""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import redis
from django.conf import settings
from django.db import connection

from retiros import antirrepeticion
from retiros.consumo import PaseConsumido, PaseInvalido, PaseVencido
from retiros.firma import firma_valida
from retiros.models import PaseQR, SesionSalida
from tests.conftest import abrir, escanear, estatico, local, rotar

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
