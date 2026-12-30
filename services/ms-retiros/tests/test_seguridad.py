"""Ataques de notes/seguridad/ataques-qr-y-auth.md que tocan a la emisión, y fallos de dependencias."""
import pytest
from django.conf import settings
from django.db import connection

from retiros.emision import tomar_turno, turno_autorizacion
from retiros.firma import firma_valida, firmar
from retiros.models import PaseEstudiante, PaseQR, SesionSalida
from tests.conftest import (
    DE_OTRO_FIJO,
    DEL_FIJO,
    DEL_PADRE,
    ESTATICOS,
    FIJO,
    OTRO_FIJO,
    OTRO_PADRE,
    OTRO_PLANTEL,
    PADRE,
    PLANTEL,
    SESIONES,
    TEMPORAL,
    abrir,
    cliente,
    estatico,
    local,
    rotar,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _reloj(reloj):
    return reloj


def fijo(perfil_id=FIJO):
    return cliente("CUIDADOR_FIJO", perfil_id)


def sin_pases() -> bool:
    return not PaseQR.objects.exists() and not SesionSalida.objects.exists()


# --- Rol, perfil y plantel salen del JWT (ataque 12) ---


@pytest.mark.parametrize("rol", ["ADMIN_SISTEMA", "ADMIN_ESCOLAR", "GUARDIA"])
def test_otros_roles_reciben_403_sin_consultar_a_nadie(red, rol):
    quien = cliente(rol, institucion_id=None if rol == "ADMIN_SISTEMA" else PLANTEL)
    assert [r.status_code for r in (abrir(quien), rotar(1, quien), estatico(quien))] == [403] * 3
    assert red.peticiones == []


def test_el_fijo_no_emite_el_codigo_de_un_temporal():
    assert estatico(fijo()).status_code == 403


def test_sin_access_401():
    api = cliente()
    api.credentials()
    assert [api.post(ruta, {}, format="json").status_code for ruta in (SESIONES, ESTATICOS)] == [401, 401]


@pytest.mark.parametrize(
    "quien, autorizacion_id",
    [
        (lambda: fijo(), DE_OTRO_FIJO),
        (lambda: fijo(), DEL_PADRE),
        (lambda: fijo(), TEMPORAL),
        (lambda: cliente(), DEL_FIJO),
        (lambda: cliente(), TEMPORAL),
        (lambda: cliente(perfil_id=OTRO_PADRE), DEL_PADRE),
        (lambda: cliente(institucion_id=OTRO_PLANTEL), DEL_PADRE),
        # Un fijo cuyo perfil coincide con el del padre no puede usar el pase del titular.
        (lambda: fijo(PADRE), DEL_PADRE),
        (lambda: cliente(perfil_id="abc"), DEL_PADRE),
    ],
)
def test_pase_ajeno_igual_que_uno_inexistente(quien, autorizacion_id):
    ajena, inexistente = abrir(quien(), autorizacion_id), abrir(quien(), 999)
    assert (ajena.status_code, ajena.json()) == (inexistente.status_code, inexistente.json())
    assert ajena.status_code == 404
    assert sin_pases()


def test_el_cuerpo_no_cambia_la_identidad():
    suplantado = {"perfil_id": OTRO_FIJO, "cuidador_id": 52, "rol": "PADRE", "institucion_id": OTRO_PLANTEL}
    assert abrir(fijo(), DE_OTRO_FIJO, **suplantado).status_code == 404
    assert abrir(**suplantado).status_code == 201
    pase = PaseQR.objects.get()
    assert (pase.institucion_id, pase.cuidador_id) == (PLANTEL, 50)


@pytest.mark.parametrize("autorizacion_id", [DEL_PADRE, DEL_FIJO, 999])
def test_estatico_solo_de_un_temporal(autorizacion_id):
    assert estatico(autorizacion_id=autorizacion_id).status_code == 404


def test_otro_padre_no_ve_el_codigo_del_temporal():
    assert estatico().status_code == 201
    assert estatico(cliente(perfil_id=OTRO_PADRE)).status_code == 404


def test_nadie_mas_rota_la_sesion():
    sesion_id = abrir().json()["sesion_id"]
    ajenos = (cliente(perfil_id=OTRO_PADRE), fijo(), cliente(institucion_id=OTRO_PLANTEL))
    respuestas = [rotar(sesion_id, quien) for quien in ajenos] + [rotar(999)]
    assert {(r.status_code, r.json()["detalle"]) for r in respuestas} == {(404, "La sesión no existe.")}
    assert PaseQR.objects.count() == 1


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"autorizacion_ids": [], "modalidad": "NORMAL"},
        {"autorizacion_ids": [DEL_PADRE, DEL_PADRE], "modalidad": "NORMAL"},
        {"autorizacion_ids": list(range(1, settings.MAX_HERMANOS_POR_PASE + 2)), "modalidad": "NORMAL"},
        {"autorizacion_ids": [0], "modalidad": "NORMAL"},
        {"autorizacion_ids": ["' OR 1=1--"], "modalidad": "NORMAL"},
        {"autorizacion_ids": [2**63], "modalidad": "NORMAL"},
        {"autorizacion_ids": [DEL_PADRE], "modalidad": "OTRA"},
        {"autorizacion_ids": [DEL_PADRE]},
    ],
)
def test_peticion_mal_formada_400(cuerpo):
    assert cliente().post(SESIONES, cuerpo, format="json").status_code == 400


# --- Sin autorización vigente no se emite (ataques 13 y 15) ---


@pytest.mark.parametrize("motivo", ["NO_VIGENTE", "FIRMA_INVALIDA", "PERSONA_BLOQUEADA"])
def test_sin_autorizacion_vigente_no_se_emite_y_no_se_dice_por_que(red, motivo, caplog):
    for fila in red.autorizaciones.values():
        fila.update(puede_retirar=False, motivo=motivo)
    for respuesta in (abrir(), estatico()):
        assert respuesta.status_code == 403
        assert motivo not in respuesta.content.decode()
    assert motivo in caplog.text
    assert sin_pases()


def test_revocada_con_la_sesion_abierta_ya_no_rota(red):
    sesion_id = abrir().json()["sesion_id"]
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="NO_VIGENTE")
    assert rotar(sesion_id).status_code == 403
    assert PaseQR.objects.count() == 1


def test_revocado_el_temporal_no_se_vuelve_a_mostrar(red):
    estatico()
    red.autorizaciones[TEMPORAL].update(puede_retirar=False, motivo="NO_VIGENTE")
    assert estatico().status_code == 403


def test_sin_vinculo_o_con_estudiante_inactivo_403(red):
    red.estudiante["estado"] = "INACTIVO"
    assert abrir().status_code == 403
    red.respuestas["ms-estudiantes"] = (403, {})
    assert abrir().status_code == 403
    assert sin_pases()


def test_token_interno_rechazado_por_ms_cuidadores_503(red):
    # Es un fallo entre servicios, no una falta del usuario.
    red.respuestas["ms-cuidadores"] = (403, {})
    assert abrir().status_code == 503
    assert sin_pases()


def test_plantel_suspendido_403(red):
    red.respuestas["ms-instituciones"] = (403, {})
    assert abrir().status_code == 403
    assert sin_pases()


# --- Si una dependencia no responde, no se emite ---


@pytest.mark.parametrize("servicio", ["ms-cuidadores", "ms-estudiantes", "ms-instituciones"])
@pytest.mark.parametrize(
    "falla", ["caido", (500, {}), (401, {}), (302, {}), (200, b"<html>"), (200, []), (200, {})]
)
def test_dependencia_caida_o_con_respuesta_rara_503(red, servicio, falla):
    if falla == "caido":
        red.caidos.add(servicio)
    else:
        red.respuestas[servicio] = falla
    for respuesta in (abrir(), estatico()):
        assert respuesta.status_code == 503
        # El nombre interno del servicio queda en el log, no en la respuesta.
        assert servicio not in respuesta.content.decode()
    assert sin_pases()


@pytest.mark.parametrize("servicio", ["ms-cuidadores", "ms-estudiantes"])
def test_al_rotar_tambien_falla_cerrado(red, servicio):
    sesion_id = abrir().json()["sesion_id"]
    red.caidos.add(servicio)
    assert rotar(sesion_id).status_code == 503
    assert PaseQR.objects.count() == 1


@pytest.mark.parametrize(
    "tabla, cambio",
    [
        ("plantel", {"zona_horaria": "Marte/Olimpo"}),
        ("plantel", {"zona_horaria": "../../etc/passwd"}),
        ("plantel", {"holgura_minutos": 600}),
        ("plantel", {"hora_apertura_qr": "04:59:00"}),
        ("plantel", {"hora_apertura_qr": "10:01:00"}),
        ("plantel", {"duracion_anticipada_minutos": 4}),
        ("plantel", {"duracion_anticipada_minutos": 31}),
        ("plantel", {"margen_previo_minutos": -1}),
        ("plantel", {"margen_previo_minutos": 31}),
        ("plantel", {"id": OTRO_PLANTEL}),
        ("curso", {"activo": False}),
        ("curso", {"hora_salida": "tarde"}),
        ("curso", {"institucion_id": OTRO_PLANTEL}),
        ("estudiante", {"institucion_id": OTRO_PLANTEL}),
        ("estudiante", {"id": 6}),
    ],
)
def test_datos_que_no_cuadran_503(red, tabla, cambio):
    getattr(red, tabla).update(cambio)
    assert abrir().status_code == 503
    assert sin_pases()


@pytest.mark.parametrize(
    "variable", ["MS_CUIDADORES_URL", "MS_ESTUDIANTES_URL", "MS_INSTITUCIONES_URL", "INTERNAL_SERVICE_TOKEN"]
)
def test_sin_configurar_503(settings, variable):
    setattr(settings, variable, "")
    assert abrir().status_code == 503
    assert sin_pases()


def test_sin_redis_no_se_emite(redis_falso):
    redis_falso.caido = True
    assert abrir().status_code == 503
    assert sin_pases()


def test_si_no_se_guarda_la_copia_el_estatico_tampoco_queda(redis_falso, monkeypatch):
    # La sesión del padre se comprueba bien y Redis cae justo al guardar la copia.
    monkeypatch.setattr(redis_falso, "exists", lambda clave: False)
    redis_falso.caido = True
    assert estatico().status_code == 503
    assert sin_pases()


def test_hueco_conocido_el_fijo_real_falla_cerrado(caplog):
    """ms-estudiantes responde 403 al fijo: no hay hora de salida, así que no se emite."""
    assert abrir(fijo(), DEL_FIJO).status_code == 503
    assert "ms-estudiantes no permite al fijo" in caplog.text
    assert sin_pases()


# --- Integridad de los pases (ataque 17) ---


CAMBIOS = {
    "institucion_id": 2,
    "cuidador_id": 52,
    "hash_token": "0" * 64,
    "numero_rotacion": 9,
    "emisor_id": 501,
    "acceso_emitido_en": local("11:00"),
    "creado_en": local("01:00"),
    "expira_en": local("23:00"),
    "usado_en": local("12:00"),
    "estado": "ANULADO",
    "firma_hmac": "0" * 64,
}


@pytest.mark.parametrize("campo", CAMBIOS)
def test_cambiar_un_campo_del_pase_rompe_la_firma(campo):
    abrir()
    assert firma_valida(PaseQR.objects.get())
    PaseQR.objects.update(**{campo: CAMBIOS[campo]})
    assert not firma_valida(PaseQR.objects.get())


@pytest.mark.parametrize("cambio", [{"ultimo_dia_consumido": "2027-01-11"}, {"tipo": "DINAMICO"}])
def test_cambiar_el_estatico_rompe_la_firma(cambio):
    estatico()
    abrir()
    if "tipo" in cambio:
        cambio = {**cambio, "sesion": SesionSalida.objects.get(), "numero_rotacion": 7}
    PaseQR.objects.filter(tipo="ESTATICO").update(**cambio)
    assert [firma_valida(p) for p in PaseQR.objects.order_by("pk")] == [False, True]


def test_volver_a_poner_disponible_un_dia_consumido_rompe_la_firma():
    """Lo que hará BE-3.2: anotar el día y volver a firmar. Borrarlo por SQL no sirve."""
    estatico()
    pase = PaseQR.objects.get()
    pase.ultimo_dia_consumido = local("12:00").date()
    pase.firma_hmac = firmar(pase)
    pase.save()
    assert firma_valida(PaseQR.objects.get())
    PaseQR.objects.update(ultimo_dia_consumido=None)
    assert not firma_valida(PaseQR.objects.get())


@pytest.mark.parametrize("accion", ["cambiar", "agregar", "quitar"])
def test_cambiar_los_estudiantes_rompe_la_firma(accion):
    abrir()
    pase = PaseQR.objects.get()
    if accion == "cambiar":
        PaseEstudiante.objects.update(estudiante_id=6)
    elif accion == "agregar":
        PaseEstudiante.objects.create(institucion_id=PLANTEL, pase=pase, estudiante_id=6, autorizacion_id=DEL_PADRE)
    else:
        PaseEstudiante.objects.all().delete()
    assert not firma_valida(PaseQR.objects.get())


def test_la_firma_depende_de_la_clave(settings):
    abrir()
    settings.HMAC_PASES_KEY = b"otra clave de al menos 32 bytes!!"
    assert not firma_valida(PaseQR.objects.get())


@pytest.mark.parametrize("cambio", [{"expira_en": local("23:00")}, {"cuidador_id": 52}, {"rotacion_actual": 9}])
def test_alargar_o_cambiar_la_sesion_en_la_base_impide_rotar(cambio, caplog):
    sesion_id = abrir().json()["sesion_id"]
    SesionSalida.objects.update(**cambio)
    assert rotar(sesion_id).status_code == 409
    assert PaseQR.objects.count() == 1
    assert "ERROR" in caplog.text


def test_reabrir_en_la_base_una_sesion_cerrada_no_sirve():
    primera = abrir().json()["sesion_id"]
    abrir()
    SesionSalida.objects.filter(pk=primera).update(estado="VIGENTE")
    assert rotar(primera).status_code == 409


def test_un_pase_alterado_no_se_vuelve_a_firmar_al_cerrar_la_sesion(caplog):
    abrir()
    PaseQR.objects.update(expira_en=local("23:00"))
    assert abrir().status_code == 201
    alterado, nuevo = PaseQR.objects.order_by("pk")
    assert not firma_valida(alterado) and firma_valida(nuevo)
    assert "Firma inválida" in caplog.text


def test_estatico_alterado_no_se_muestra():
    estatico()
    PaseQR.objects.update(expira_en=local("13:30", "2027-06-30"))
    assert estatico().status_code == 409


# --- Turno en SQL Server ---


class _Cursor:
    def __init__(self, resultado):
        self.resultado, self.llamadas = resultado, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, parametros):
        self.llamadas.append((sql, parametros))

    def fetchone(self):
        return (self.resultado,)


@pytest.mark.parametrize("resultado", [0, 1, -1])
def test_turno_por_autorizacion_en_sql_server(monkeypatch, resultado):
    """Solo comprueba la llamada: la espera real necesita SQL Server."""
    from retiros.emision import ConflictoPase

    cursor = _Cursor(resultado)
    monkeypatch.setattr(connection, "vendor", "microsoft")
    monkeypatch.setattr(connection, "cursor", lambda: cursor)
    if resultado < 0:
        with pytest.raises(ConflictoPase):
            tomar_turno(turno_autorizacion(PLANTEL, DEL_PADRE))
    else:
        tomar_turno(turno_autorizacion(PLANTEL, DEL_PADRE))
    ((sql, parametros),) = cursor.llamadas
    assert "sp_getapplock" in sql and parametros == [f"pases:{PLANTEL}:{DEL_PADRE}"]
