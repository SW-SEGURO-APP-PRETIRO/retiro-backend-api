"""Criterios de aceptación de BE-3.4 (#34): la puerta, la jornada y la entrega parcial."""
import pytest
from django.conf import settings

from retiros.firma import firmar
from retiros.models import PaseEstudiante, PaseQR, Retiro, SesionSalida
from tests.conftest import (
    CURSO,
    DEL_FIJO,
    DEL_PADRE,
    ESTUDIANTE,
    FIJO,
    FOTO_PADRE,
    FOTO_PNG,
    GUARDIA,
    OTRA_PUERTA,
    PADRE,
    PLANTEL,
    PUERTA,
    TEMPORAL,
    abrir,
    cliente,
    estatico,
    guardia,
    local,
    rotar,
    validar,
)

pytestmark = pytest.mark.django_db

PROHIBIDOS = ("telefono", "correo", "direccion", "email", "foto_key", "foto_documento_key", "fecha_nacimiento")


def dato(respuesta, codigo=200):
    assert respuesta.status_code == codigo, respuesta.content.decode()
    return respuesta.json()


def _vigente():
    pase = PaseQR.objects.get()
    assert pase.estado == "VIGENTE" and pase.usado_en is None and not Retiro.objects.exists()
    return pase


# --- La puerta acepta dentro de la ventana y no registra el retiro ---


def test_el_guardia_ve_la_foto_del_padre_y_la_del_estudiante(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    respuesta = validar(token)
    cuerpo = dato(respuesta)
    assert respuesta["Cache-Control"] == "no-store" and respuesta["Pragma"] == "no-cache"
    assert (cuerpo["tipo"], cuerpo["modalidad"]) == ("DINAMICO", "NORMAL")
    quien = cuerpo["quien_retira"]
    assert (quien["nombres"], quien["apellidos"], quien["numero_documento"]) == ("Ana", "Paz", "1710034065")
    assert quien["foto_documento"] == {"contenido": FOTO_PADRE, "tipo": "image/png"}
    fotos = [p for p in red.peticiones if p.ruta.endswith("/foto-documento/")]
    assert len(fotos) == 1 and fotos[0].servicio == "ms-identidades"
    assert fotos[0].cabeceras["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
    assert "Authorization" not in fotos[0].cabeceras
    estudiante = cuerpo["estudiantes"][0]
    assert estudiante["estudiante_id"] == ESTUDIANTE and estudiante["pendiente"] is True
    assert estudiante["foto_documento"] == {"contenido": FOTO_PNG, "tipo": "image/png"}
    assert estudiante["numero_documento"] == "1750044063"
    assert not any(clave in respuesta.content.decode() for clave in PROHIBIDOS)
    assert not Retiro.objects.exists()
    assert PaseQR.objects.get().estado == "USADO"
    # El mismo día se puede abrir otro pase: la entrega parcial no bloquea la emisión.
    assert dato(abrir(), 201)["token"] != token


def test_la_anticipada_se_acepta_al_generarla_aunque_falte_para_la_salida(reloj):
    reloj(local("11:00"))
    token = dato(abrir(modalidad="ANTICIPADA"), 201)["token"]
    cuerpo = dato(validar(token))
    assert cuerpo["modalidad"] == "ANTICIPADA"
    assert cuerpo["quien_retira"]["foto_documento"] == {"contenido": FOTO_PADRE, "tipo": "image/png"}


def test_el_fijo_si_lleva_la_foto_de_su_documento(reloj, fijo_visible, red):
    reloj(local("12:50"))
    token = dato(abrir(cliente("CUIDADOR_FIJO", FIJO), DEL_FIJO), 201)["token"]
    quien = dato(validar(token))["quien_retira"]
    assert quien["foto_documento"] == {"contenido": FOTO_PNG, "tipo": "image/png"}
    assert not any(p.ruta.endswith("/foto-documento/") for p in red.peticiones)


def test_el_temporal_se_acepta_en_la_misma_ventana_y_sigue_vigente(reloj, red):
    reloj(local("12:50"))
    token = dato(estatico(), 201)["token"]
    cuerpo = dato(validar(token))
    assert cuerpo["modalidad"] is None
    assert cuerpo["quien_retira"]["foto_documento"] == {"contenido": FOTO_PNG, "tipo": "image/png"}
    assert not any(p.ruta.endswith("/foto-documento/") for p in red.peticiones)
    pase = PaseQR.objects.get()
    assert pase.estado == "VIGENTE" and pase.ultimo_dia_consumido.isoformat() == "2027-01-11"


def test_un_retiro_ya_registrado_deja_al_estudiante_en_no_pendiente(reloj):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    Retiro.objects.create(
        pase=PaseQR.objects.get(), institucion_id=PLANTEL, guardia_perfil_id=GUARDIA, puerta_id=PUERTA,
        estudiante_id=ESTUDIANTE, fecha_local="2027-01-11",
    )
    assert dato(validar(token))["estudiantes"][0]["pendiente"] is False
    assert Retiro.objects.count() == 1


# --- Antes de la ventana no se consume ni cuenta ---


def test_llegar_antes_del_margen_no_consume_ni_cuenta(reloj, bus, redis_falso, red):
    reloj(local("11:00"))
    token = dato(abrir(), 201)["token"]
    respuesta = validar(token)
    assert dato(respuesta, 409) == {"detalle": "Todavía no es hora."}
    assert not any(p.ruta.endswith("/foto-documento/") for p in red.peticiones)
    _vigente()
    assert SesionSalida.objects.get().estado == "VIGENTE"
    assert bus.alertas == []
    assert [evento["detalle"]["motivo"] for evento in bus.auditoria] == ["TODAVIA_NO_ES_HORA"]
    assert not any(clave.startswith("retiros:qr_rechazados:") for clave in redis_falso.datos)
    reloj(local("12:50"))
    # La imagen de las 11:00 caduca a los 30 s. La sesión sigue abierta y se rota.
    fresco = dato(rotar(SesionSalida.objects.get().pk), 200)["token"]
    assert validar(fresco).status_code == 200


@pytest.mark.parametrize(
    ("margen", "temprano", "a_tiempo"),
    [(0, "12:59:59", "13:00:00"), (30, "12:29:59", "12:30:00")],
)
def test_el_margen_es_el_del_plantel(reloj, red, margen, temprano, a_tiempo):
    red.plantel["margen_previo_minutos"] = margen
    reloj(local(temprano))
    token = dato(abrir(), 201)["token"]
    assert dato(validar(token), 409)["detalle"] == "Todavía no es hora."
    _vigente()
    reloj(local(a_tiempo))
    assert validar(dato(abrir(), 201)["token"]).status_code == 200


def test_la_hora_especial_adelanta_la_ventana(reloj, red):
    red.estudiante["hora_salida_especial"] = "11:00:00"
    reloj(local("10:44:59"))
    token = dato(abrir(), 201)["token"]
    assert dato(validar(token), 409)["detalle"] == "Todavía no es hora."
    reloj(local("10:45:00"))
    assert validar(dato(abrir(), 201)["token"]).status_code == 200


def test_un_codigo_vencido_no_se_anuncia_como_temprano(reloj):
    reloj(local("12:00"))
    token = dato(abrir(), 201)["token"]
    reloj(local("12:40"))
    assert dato(validar(token), 409)["detalle"] == "El código ya no está vigente."


def test_si_el_colegio_atrasa_la_salida_el_limite_firmado_sigue_vencido(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.curso["hora_salida"] = "18:00:00"
    reloj(local("14:00"))
    assert dato(validar(token), 409)["detalle"] == "El código ya no está vigente."


def test_si_el_colegio_atrasa_la_salida_antes_del_margen_no_se_consume(reloj, red, redis_falso):
    reloj(local("07:00"))
    sesion = dato(abrir(), 201)
    red.curso["hora_salida"] = "18:00:00"
    reloj(local("11:00"))
    token = dato(rotar(sesion["sesion_id"]), 200)["token"]
    assert dato(validar(token), 409)["detalle"] == "Todavía no es hora."
    actual = PaseQR.objects.get(numero_rotacion=2)
    assert actual.estado == "VIGENTE" and actual.usado_en is None and not Retiro.objects.exists()
    assert SesionSalida.objects.get().estado == "VIGENTE"
    assert not any(clave.startswith("retiros:qr_rechazados:") for clave in redis_falso.datos)


def test_un_qr_dinamico_revocado_antes_del_margen_no_se_dice_temprano(reloj, red, redis_falso):
    reloj(local("07:00"))
    sesion = dato(abrir(), 201)
    reloj(local("11:00"))
    token = dato(rotar(sesion["sesion_id"]), 200)["token"]
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="NO_VIGENTE")
    assert dato(validar(token), 403)["detalle"] == "La autorización no permite retirar al estudiante."
    actual = PaseQR.objects.get(numero_rotacion=2)
    assert actual.estado == "VIGENTE" and actual.usado_en is None and not Retiro.objects.exists()
    assert SesionSalida.objects.get().estado == "VIGENTE"
    assert not any(clave.startswith("retiros:qr_rechazados:") for clave in redis_falso.datos)


def test_si_el_colegio_atrasa_la_salida_el_temporal_tampoco_se_consume(reloj, red, redis_falso):
    reloj(local("07:00"))
    token = dato(estatico(), 201)["token"]
    red.curso["hora_salida"] = "18:00:00"
    reloj(local("11:00"))
    assert dato(validar(token), 409)["detalle"] == "Todavía no es hora."
    pase = PaseQR.objects.get()
    assert pase.estado == "VIGENTE" and pase.ultimo_dia_consumido is None
    assert not any(clave.startswith("retiros:qr_rechazados:") for clave in redis_falso.datos)


def test_la_anticipada_vencida_no_se_anuncia_como_temprano(reloj):
    reloj(local("11:00"))
    sesion = dato(abrir(modalidad="ANTICIPADA"), 201)
    reloj(local("11:19:40"))
    token = dato(rotar(sesion["sesion_id"]), 200)["token"]
    reloj(local("11:20"))
    assert dato(validar(token), 409)["detalle"] == "El código ya no está vigente."
    assert SesionSalida.objects.get().estado == "VIGENTE"
    assert PaseQR.objects.get(numero_rotacion=2).estado == "VIGENTE"


def test_la_entrega_parcial_deja_al_hermano_sin_entregar(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    pase = PaseQR.objects.get()
    otra = red._autorizacion(200, 50, "FIJO", PADRE, es_titular=True)
    otra["estudiante_id"] = 6
    red.autorizaciones[200] = otra
    red.estudiantes_extra[6] = {
        "id": 6, "institucion_id": PLANTEL, "nombres": "Lua", "apellidos": "Paz",
        "numero_documento": "1799999999", "estado": "ACTIVO", "curso_id": CURSO,
        "hora_salida_especial": None, "foto_documento": {"contenido": FOTO_PNG, "tipo": "image/png"},
    }
    PaseEstudiante.objects.create(institucion_id=PLANTEL, pase=pase, estudiante_id=6, autorizacion_id=200)
    pase.firma_hmac = firmar(pase)
    pase.save(update_fields=["firma_hmac"])
    Retiro.objects.create(
        pase=pase, institucion_id=PLANTEL, guardia_perfil_id=GUARDIA, puerta_id=PUERTA,
        estudiante_id=ESTUDIANTE, fecha_local="2027-01-11",
    )
    por_id = {fila["estudiante_id"]: fila["pendiente"] for fila in dato(validar(token))["estudiantes"]}
    assert por_id == {ESTUDIANTE: False, 6: True}
    assert Retiro.objects.count() == 1
    assert abrir(None, 200).status_code == 201


def test_a_las_13_20_el_normal_entra_y_la_anticipada_ya_no_se_genera(reloj):
    reloj(local("13:20"))
    assert validar(dato(abrir(), 201)["token"]).status_code == 200
    assert abrir(modalidad="ANTICIPADA").status_code == 409


def test_el_temporal_de_otro_dia_no_se_dice_temprano(reloj, red):
    red.autorizaciones[TEMPORAL]["fecha_inicio"] = "2027-01-12"
    reloj(local("11:00"))
    token = dato(estatico(), 201)["token"]
    assert dato(validar(token), 403)["detalle"] == "La autorización no es para hoy."
    assert PaseQR.objects.get().ultimo_dia_consumido is None


def test_horas_de_salida_distintas_no_consumen(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    pase = PaseQR.objects.get()
    otra = red._autorizacion(200, 50, "FIJO", 10, es_titular=True)
    otra["estudiante_id"] = 6
    red.autorizaciones[200] = otra
    red.estudiantes_extra[6] = {
        "id": 6, "institucion_id": PLANTEL, "nombres": "Lua", "apellidos": "Paz",
        "numero_documento": "1799999999", "estado": "ACTIVO", "curso_id": CURSO,
        "hora_salida_especial": "15:00:00", "foto_documento": {"contenido": FOTO_PNG, "tipo": "image/png"},
    }
    PaseEstudiante.objects.create(institucion_id=PLANTEL, pase=pase, estudiante_id=6, autorizacion_id=200)
    pase.firma_hmac = firmar(pase)
    pase.save(update_fields=["firma_hmac"])
    assert validar(token).status_code == 503
    _vigente()


# --- Jornada, puerta y rol, antes de mirar el código ---


def test_fuera_de_la_jornada_no_consume_ni_alerta(reloj, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    reloj(local("19:00"))
    assert dato(validar(token), 403)["detalle"] == "Fuera de su jornada."
    _vigente()
    assert bus.auditoria == [] and bus.alertas == []


def test_un_sabado_esta_fuera_de_la_jornada(reloj):
    reloj(local("12:50", "2027-01-16"))
    token = dato(abrir(), 201)["token"]
    assert dato(validar(token), 403)["detalle"] == "Fuera de su jornada."
    _vigente()


def test_otra_puerta_no_consume(reloj, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    assert dato(validar(token, OTRA_PUERTA), 403)["detalle"] == "Esta no es su puerta asignada."
    _vigente()
    assert bus.auditoria == []


def test_la_puerta_inactiva_no_autoriza(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.puertas[PUERTA]["activa"] = False
    assert dato(validar(token), 403)["detalle"] == "No puede validar en esta puerta."
    _vigente()


def test_sin_membresia_activa_no_puede_validar(reloj, red, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.guardia["membresia"] = None
    assert dato(validar(token), 403)["detalle"] == "No puede validar en esta puerta."
    _vigente()
    assert bus.auditoria == [] and bus.alertas == []
    red.guardia["membresia"] = {
        "institucion_id": PLANTEL, "rol": "GUARDIA", "estado": "SUSPENDIDA", "puerta_id": PUERTA,
        "hora_inicio": "07:00:00", "hora_fin": "18:00:00", "dias_semana": [1, 2, 3, 4, 5],
    }
    assert dato(validar(token), 403)["detalle"] == "No puede validar en esta puerta."
    _vigente()
    red.guardia["membresia"] = "rota"
    assert dato(validar(token), 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
    _vigente()


def test_otro_rol_recibe_403_sin_mirar_el_codigo():
    respuesta = cliente().post("/api/v1/retiros/validar/", {"token": "a" * 43, "puerta_id": PUERTA}, format="json")
    assert dato(respuesta, 403)["detalle"] == "Esta acción requiere el rol GUARDIA."
    assert not PaseQR.objects.exists()


def test_el_estudiante_inactivo_o_sin_foto_no_consume(reloj, red, bus):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.estudiante["estado"] = "INACTIVO"
    assert dato(validar(token), 403)["detalle"] == "El estudiante no está activo."
    _vigente()
    red.estudiante["estado"] = "ACTIVO"
    red.estudiante["sin_foto"] = True
    assert dato(validar(token), 403)["detalle"] == "Falta la foto del documento del estudiante."
    _vigente()
    assert bus.alertas == []
    assert [evento["detalle"]["motivo"] for evento in bus.auditoria] == ["ESTUDIANTE_INACTIVO", "FOTO_ESTUDIANTE"]


def test_sin_foto_del_fijo_no_consume(reloj, red, fijo_visible):
    reloj(local("12:50"))
    token = dato(abrir(cliente("CUIDADOR_FIJO", FIJO), DEL_FIJO), 201)["token"]
    red.autorizaciones[DEL_FIJO]["es_titular"] = False
    # La ficha del doble siempre manda foto. Se apaga solo para este caso.
    original = red._ficha_quien
    red._ficha_quien = lambda fila: {**original(fila), "foto_documento": None, "es_titular": False}
    assert dato(validar(token), 403)["detalle"] == "Falta la foto del documento de quien retira."
    _vigente()


def test_si_estudiantes_no_responde_no_se_consume(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.caidos.add("ms-estudiantes")
    respuesta = validar(token)
    assert dato(respuesta, 503)["detalle"] == "No se pudo comprobar el pase. No se autorizó el retiro."
    assert "emitió" not in respuesta.content.decode()
    _vigente()


def test_un_codigo_desconocido_si_cuenta(reloj, redis_falso, bus):
    reloj(local("12:50"))
    assert dato(validar("a" * 43), 404)["detalle"] == "El código no es válido."
    assert any(clave.startswith("retiros:qr_rechazados:") for clave in redis_falso.datos)
    assert bus.auditoria[0]["detalle"]["motivo"] == "NO_EXISTE"


def test_el_cortacircuito_deja_de_llamar_al_servicio_caido(reloj, red):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    red.caidos.add("ms-estudiantes")

    def pedidos():
        return [p for p in red.peticiones if p.servicio == "ms-estudiantes"]

    for _ in range(5):
        assert validar(token).status_code == 503
    despues = len(pedidos())
    assert validar(token).status_code == 503
    assert len(pedidos()) == despues
    _vigente()


def test_los_logs_no_llevan_token_cedula_ni_foto(reloj, caplog):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    caplog.set_level("DEBUG")
    dato(validar(token))
    for secreto in (token, FOTO_PNG, "1710034065", "1750044063", "0999999999", "0991111111", "ana@example.com"):
        assert secreto not in caplog.text


def test_el_guardia_no_necesita_step_up(reloj):
    reloj(local("12:50"))
    token = dato(abrir(), 201)["token"]
    assert validar(token, quien=guardia(step_up=False)).status_code == 200
