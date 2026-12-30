"""BE-3.7 (#37): el hueco que #31–#36 no afirman por HTTP.

Replay, expiración, puerta errónea, tres y cinco inválidos, entrega parcial, caída de
dependencias y fallos de MinIO o RabbitMQ ya tienen prueba. El YAML de ms-retiros ya
está generado; aquí se afirma que ese contrato publicado nombra los rechazos de la puerta.
Lo que faltaba es la respuesta HTTP del segundo escaneo y de la firma adulterada, la
persona bloqueada en la puerta y al confirmar, el 403 de ADMIN_SISTEMA al validar, y el
doble retiro cuando el día local sigue y el de UTC ya cambió.
"""
from datetime import UTC
from pathlib import Path

import pytest
import yaml

from retiros.almacen import AlmacenEnMemoria, usar
from retiros.models import PaseQR, Retiro, SesionSalida
from tests.conftest import DEL_PADRE, PLANTEL, PUERTA, abrir, cliente, local, validar
from tests.test_criterios_be35 import confirmar

pytestmark = pytest.mark.django_db

VALIDAR = "/api/v1/retiros/validar/"
CONTRATO = Path(__file__).resolve().parents[3] / "contracts" / "openapi-ms-retiros.yaml"
RUTAS = {
    "/api/v1/retiros/",
    "/api/v1/retiros/{id}/evidencia/",
    "/api/v1/retiros/pases/estaticos/",
    "/api/v1/retiros/sesiones/",
    "/api/v1/retiros/sesiones/{id}/rotar/",
    "/api/v1/retiros/validar/",
}


@pytest.fixture
def memoria():
    caja = AlmacenEnMemoria()
    usar(caja)
    yield caja
    usar(None)


def test_el_segundo_escaneo_en_la_puerta_responde_que_ya_se_uso(reloj):
    reloj(local("12:50"))
    token = abrir().json()["token"]
    assert validar(token).status_code == 200

    repetido = validar(token)

    assert repetido.status_code == 409
    assert repetido.json()["detalle"] == "El código ya se usó."
    assert "REPETIDO" not in repetido.content.decode()
    assert token not in repetido.content.decode()
    assert PaseQR.objects.filter(estado="USADO").count() == 1


def test_la_puerta_no_dice_que_la_firma_fue_adulterada(reloj, bus):
    reloj(local("12:50"))
    token = abrir().json()["token"]
    pase = PaseQR.objects.get()
    antes = (pase.firma_hmac, pase.estado)
    pase.expira_en = local("23:00")
    pase.save(update_fields=["expira_en"])

    respuesta = validar(token)

    assert respuesta.status_code == 404
    assert respuesta.json()["detalle"] == "El código no es válido."
    texto = respuesta.content.decode().lower()
    assert "firma" not in texto and "hmac" not in texto
    assert token not in respuesta.content.decode()
    assert PaseQR.objects.values_list("firma_hmac", "estado").get() == antes
    assert not Retiro.objects.exists()
    assert [alerta["destinos"] for alerta in bus.alertas] == [["ADMIN_ESCOLAR", "ADMIN_SISTEMA"]]
    assert [evento["detalle"]["motivo"] for evento in bus.auditoria] == ["FIRMA_INVALIDA"]


def test_una_persona_bloqueada_no_pasa_la_puerta_ni_se_dice_por_que(reloj, red, bus):
    reloj(local("12:50"))
    token = abrir().json()["token"]
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="PERSONA_BLOQUEADA")

    respuesta = validar(token)

    assert respuesta.status_code == 403
    assert respuesta.json()["detalle"] == "La autorización no permite retirar al estudiante."
    assert "PERSONA_BLOQUEADA" not in respuesta.content.decode()
    assert "bloquead" not in respuesta.content.decode().lower()
    assert token not in respuesta.content.decode()
    pase = PaseQR.objects.get()
    assert pase.estado == "VIGENTE" and pase.usado_en is None
    assert SesionSalida.objects.get().estado == "VIGENTE"
    assert not Retiro.objects.exists()
    assert bus.alertas == []
    assert [evento["detalle"]["motivo"] for evento in bus.auditoria] == ["PERSONA_BLOQUEADA"]


def test_no_se_registra_la_entrega_si_la_persona_queda_bloqueada(reloj, red, memoria):
    reloj(local("12:50"))
    token = abrir().json()["token"]
    assert validar(token).status_code == 200
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="PERSONA_BLOQUEADA")

    respuesta = confirmar(token)

    assert respuesta.status_code == 403
    assert respuesta.json()["detalle"] == "La autorización no permite retirar al estudiante."
    assert "PERSONA_BLOQUEADA" not in respuesta.content.decode()
    assert not Retiro.objects.exists()
    assert memoria.objetos == {}


def test_admin_sistema_recibe_403_al_validar_sin_consultar_a_nadie(red):
    cuerpo = {"token": "a" * 43, "puerta_id": PUERTA}
    con_plantel = cliente("ADMIN_SISTEMA", 41, institucion_id=PLANTEL)
    assert con_plantel.post(VALIDAR, cuerpo, format="json").status_code == 401

    quien = cliente("ADMIN_SISTEMA", 41, institucion_id=None)
    respuesta = quien.post(VALIDAR, cuerpo, format="json")

    assert respuesta.status_code == 403
    assert respuesta.json()["detalle"] == "Esta acción requiere el rol GUARDIA."
    assert red.peticiones == []
    assert not PaseQR.objects.exists()


def test_el_doble_retiro_sigue_el_dia_local_aunque_utc_ya_cambio(reloj, red, memoria):
    """A las 20:00 de Ecuador ya es el día siguiente en UTC. La entrega usa el día del plantel."""
    red.curso["hora_salida"] = "20:00:00"
    red.guardia["membresia"]["hora_fin"] = "21:00:00"
    reloj(local("20:00"))

    alta = abrir()
    assert alta.status_code == 201, alta.content
    token = alta.json()["token"]
    assert validar(token).status_code == 200
    assert confirmar(token).status_code == 201
    fila = Retiro.objects.get()
    assert fila.fecha_local.isoformat() == "2027-01-11"
    assert fila.fecha_hora.astimezone(UTC).date().isoformat() == "2027-01-12"
    assert len(memoria.objetos) == 1

    otro = abrir()
    assert otro.status_code == 201, otro.content
    assert validar(otro.json()["token"]).status_code == 200
    repetido = confirmar(otro.json()["token"])
    assert repetido.status_code == 409
    assert repetido.json()["detalle"] == "El estudiante ya fue entregado hoy."
    assert Retiro.objects.count() == 1
    assert len(memoria.objetos) == 1

    reloj(local("20:00", "2027-01-12"))
    siguiente = abrir()
    assert siguiente.status_code == 201, siguiente.content
    assert validar(siguiente.json()["token"]).status_code == 200
    assert confirmar(siguiente.json()["token"]).status_code == 201
    assert {item.fecha_local.isoformat() for item in Retiro.objects.all()} == {"2027-01-11", "2027-01-12"}
    assert len(memoria.objetos) == 2


def test_el_openapi_publicado_nombra_los_rechazos_de_la_puerta():
    contrato = yaml.safe_load(CONTRATO.read_text(encoding="utf-8"))
    assert contrato["openapi"].startswith("3.0.")
    assert contrato["info"]["title"] == "Retiro Escolar Seguro · ms-retiros"
    assert set(contrato["paths"]) == RUTAS | {"/health"}

    validar_pase = contrato["paths"]["/api/v1/retiros/validar/"]["post"]["responses"]
    assert "ya se usó" in validar_pase["409"]["description"]
    assert "ya no está vigente" in validar_pase["409"]["description"]
    assert validar_pase["404"]["description"] == "El código no es válido."
    assert "dependencia no responde" in validar_pase["503"]["description"]

    confirmar_retiro = contrato["paths"]["/api/v1/retiros/"]["post"]["responses"]
    assert "ya salió hoy" in confirmar_retiro["409"]["description"]

    for ruta, operaciones in contrato["paths"].items():
        if not ruta.startswith("/api/"):
            continue
        for metodo, operacion in operaciones.items():
            assert {"401", "403"} <= set(operacion["responses"]), (metodo, ruta)
