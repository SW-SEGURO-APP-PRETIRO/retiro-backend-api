"""La puerta muestra la foto de cédula del padre y no consume el QR si no puede leerla (#119)."""
import pytest

from retiros import puertos
from retiros.models import PaseQR, Retiro
from retiros.puertos import ServicioNoDisponible
from tests.conftest import DEL_PADRE, FOTO_PADRE, PADRE, PLANTEL, abrir, local, validar
from tests.test_criterios_be34 import dato

pytestmark = pytest.mark.django_db


def _vigente():
    pase = PaseQR.objects.get()
    assert pase.estado == "VIGENTE" and pase.usado_en is None and not Retiro.objects.exists()
    return pase


def test_la_foto_sale_de_identidades_y_no_de_la_ficha(reloj, red):
    reloj(local("12:50"))
    red.foto_padre = {
        "contenido": FOTO_PADRE, "tipo": "image/png", "telefono": "0990000000", "foto_documento_key": "secreta",
    }
    token = dato(abrir(), 201)["token"]
    cuerpo = dato(validar(token))
    quien = cuerpo["quien_retira"]
    assert quien["foto_documento"] == {"contenido": FOTO_PADRE, "tipo": "image/png"}
    assert quien["numero_documento"] == "1710034065"
    assert "0990000000" not in str(cuerpo) and "secreta" not in str(cuerpo)
    assert "telefono" not in cuerpo["quien_retira"]


def test_si_identidades_no_responde_no_se_consume(reloj, red, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.foto_padre_caida = True
    respuesta = validar(token)
    assert dato(respuesta, 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
    _vigente()
    assert bus.alertas == [] and bus.auditoria == []


def test_si_la_foto_no_se_puede_leer_no_se_consume(reloj, red, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.foto_padre_estado = 503
    assert dato(validar(token), 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
    _vigente()
    red.foto_padre_estado = None
    red.foto_padre = {"contenido": "!!!", "tipo": "image/png"}
    assert dato(validar(token), 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
    _vigente()
    assert bus.alertas == [] and bus.auditoria == []


def test_un_padre_que_identidades_no_reconoce_no_consume(reloj, red, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.foto_padre = None
    assert dato(validar(token), 403)["detalle"] == "Falta la foto del documento de quien retira."
    _vigente()
    assert bus.alertas == []
    assert [evento["detalle"]["motivo"] for evento in bus.auditoria] == ["FOTO_QUIEN_RETIRA"]


def test_la_foto_usa_la_verificacion_que_ya_autorizo(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    antes = len(red.peticiones)
    dato(validar(token))
    hechas = red.peticiones[antes:]
    verificaciones = [i for i, p in enumerate(hechas) if p.ruta.endswith("/verificacion/")]
    fotos = [i for i, p in enumerate(hechas) if p.ruta.endswith("/foto-documento/")]
    # Una lectura para autorizar y otra al consumir. La foto va entre las dos, sin una tercera.
    assert len(verificaciones) == 2 and len(fotos) == 1
    assert verificaciones[0] < fotos[0] < verificaciones[1]


def test_cinco_422_no_cuentan_en_el_cortacircuito(red):
    red.foto_padre_estado = 422
    cliente = puertos.Identidades("http://ms-identidades:8000", "token-de-prueba")
    for _ in range(5):
        with pytest.raises(ServicioNoDisponible):
            cliente.foto_padre(perfil_id=PADRE, institucion_id=PLANTEL)
    breaker = puertos._breaker("ms-identidades")
    assert breaker.current_state == "closed"
    assert breaker.fail_counter == 0


def test_cinco_fotos_ilegibles_no_abren_el_cortacircuito(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.foto_padre_estado = 422
    for _ in range(5):
        assert dato(validar(token), 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
        _vigente()
    red.foto_padre_estado = None
    antes = len([p for p in red.peticiones if p.servicio == "ms-identidades"])
    assert validar(token).status_code == 200
    assert len([p for p in red.peticiones if p.servicio == "ms-identidades"]) > antes


def test_un_pase_que_ya_no_autoriza_no_pide_la_foto(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="NO_VIGENTE")
    assert dato(validar(token), 403)["detalle"] == "La autorización no permite retirar al estudiante."
    _vigente()
    assert not any(p.ruta.endswith("/foto-documento/") for p in red.peticiones)


def test_si_el_estudiante_no_coincide_no_pide_la_foto(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.autorizaciones[DEL_PADRE]["estudiante_id"] = red.autorizaciones[DEL_PADRE]["estudiante_id"] + 1
    assert dato(validar(token), 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
    _vigente()
    assert not any(p.ruta.endswith("/foto-documento/") for p in red.peticiones)


def test_un_perfil_distinto_no_entrega_la_foto_del_padre(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.autorizaciones[DEL_PADRE]["perfil_id"] = PADRE + 1
    assert dato(validar(token), 403)["detalle"] == "Falta la foto del documento de quien retira."
    _vigente()
    ruta = f"/padres/{PADRE + 1}/foto-documento/"
    assert any(p.ruta.endswith(ruta) for p in red.peticiones)
