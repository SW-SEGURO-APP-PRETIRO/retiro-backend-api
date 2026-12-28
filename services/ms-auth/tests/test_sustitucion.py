"""`POST cuentas/<id>/sustituir/`: cambiar a un administrador escolar sin dejar el plantel en cero (BE-1.10)."""
import logging
from datetime import timedelta

import pytest
import redis
from django.core import mail
from django.utils import timezone

from cuentas import altas, correo, identidades
from cuentas.models import Usuario
from tests.conftest import CORREO
from tests.plantel import PlantelFalso
from tests.test_administracion import ADMIN, administrador, fallo  # noqa: F401
from tests.test_sesiones import abrir, rechazo  # noqa: F401

LUIS = {
    "correo": "Luis@example.com", "cedula": "1710034065", "nombres": "Luis", "apellidos": "Vera",
    "telefono": "+593 99-123-4567",
}


class Escena:
    """Un plantel (7) con una sola administradora, Rosa, y un ADMIN_SISTEMA con `step_up`."""

    def __init__(self, enviar, administrador, cuenta, plantel):  # noqa: F811
        self.admin, self.normal, self.delicado = administrador()
        self.cuenta, self.plantel, self._enviar = cuenta, plantel, enviar
        self.rosa, _ = cuenta()
        plantel.poner(self.rosa.pk)

    def pedir(self, anterior=None, access=None, **cuerpo):
        cuerpo = {"institucion_id": 7, **(cuerpo or {"persona": LUIS})}
        return self._enviar(f"cuentas/{anterior or self.rosa.pk}/sustituir", access=access or self.delicado, **cuerpo)

    def otra(self, email="otra@example.com", membresia=None, **opciones) -> Usuario:
        usuario, _ = self.cuenta(email=email, **opciones)
        if membresia is not None:
            self.plantel.poner(usuario.pk, **membresia)
        return usuario

    def luis(self) -> Usuario:
        return Usuario.objects.get(correo="luis@example.com")

    def rechazada(self, respuesta, motivo) -> bool:
        """409 con ese motivo, y Rosa sigue siendo administradora."""
        assert fallo(respuesta) == (409, "CONFLICTO")
        assert respuesta.json()["error"]["detalles"] == {"motivo": motivo}
        return self.rosa.pk in self.plantel.administradores() and self.plantel.sustituciones == []


@pytest.fixture
def plantel(monkeypatch):
    falso = PlantelFalso()
    monkeypatch.setattr(identidades, "identidades", lambda: falso)
    return falso


@pytest.fixture
def escena(enviar, administrador, cuenta, plantel):  # noqa: F811
    return Escena(enviar, administrador, cuenta, plantel)


# --- Lo que pide el issue ---


def test_una_persona_nueva_recibe_su_clave_y_el_anterior_sale(escena, plantel, eventos):
    respuesta = escena.pedir()
    luis = escena.luis()
    assert respuesta.status_code == 200 and respuesta["Cache-Control"] == "no-store"
    assert respuesta.json()["datos"] == {
        "institucion_id": 7, "anterior_usuario_id": escena.rosa.pk, "nuevo_usuario_id": luis.pk,
    }
    assert plantel.administradores() == [luis.pk]
    assert (luis.estado_cuenta, luis.contrasena_temporal) == ("ACTIVA", True)
    assert [m.to for m in mail.outbox] == [["luis@example.com"]]
    # Con quién actúa y desde dónde, para la bitácora de `ms-identidades`.
    (enviado,) = plantel.sustituciones
    assert (enviado["actor_id"], enviado["ip_origen"]) == (escena.admin.pk, "127.0.0.1")
    ultimo = eventos[-1]
    assert (ultimo["tipo"], ultimo["resultado"], ultimo["actor_id"], ultimo["detalle"]["usuario_id"]) == (
        "cuenta.sustituida", "EXITO", escena.admin.pk, escena.rosa.pk,
    )


@pytest.mark.parametrize("activa", [True, False])
def test_una_cuenta_que_es_o_fue_administradora_del_plantel(activa, escena, plantel):
    otra = escena.otra(membresia={"activa": activa})
    assert escena.pedir(nuevo_usuario_id=otra.pk).status_code == 200
    # Ya tiene su clave: no se le envía otra.
    assert plantel.administradores() == [otra.pk] and mail.outbox == []


def test_se_puede_sustituir_a_una_cuenta_bloqueada(escena, plantel):
    Usuario.objects.filter(pk=escena.rosa.pk).update(estado_cuenta="BLOQUEADA", estado_previo="ACTIVA")
    assert escena.pedir().status_code == 200 and plantel.administradores() == [escena.luis().pk]


def test_solo_admin_sistema_con_step_up(escena, plantel, enviar, abrir):  # noqa: F811
    assert fallo(escena.pedir(access=escena.normal)) == (403, "REAUTENTICACION_REQUERIDA")
    assert rechazo(escena.pedir(access="x")) == "TOKEN_INVALIDO"
    _, _, tokens = abrir(email="padre@example.com")
    assert fallo(escena.pedir(access=tokens["access"])) == (403, "PERMISO_DENEGADO")
    assert plantel.hechas == [] and plantel.administradores() == [escena.rosa.pk]


# --- El plantel nunca queda en cero ---


@pytest.mark.parametrize("paso, corte, administradores", [
    ("crear_perfil", "antes", 1), ("crear_perfil", "despues", 2),
    ("sustituir", "antes", 2), ("sustituir", "despues", 1),
])
def test_si_un_paso_falla_repetir_la_misma_peticion_la_completa(paso, corte, administradores, escena, plantel):
    plantel.cortes[paso] = corte
    assert fallo(escena.pedir()) == (503, "SERVICIO_NO_DISPONIBLE")
    assert len(plantel.administradores()) == administradores
    assert escena.pedir().status_code == 200
    luis = escena.luis()
    assert plantel.administradores() == [luis.pk] and luis.estado_cuenta == "ACTIVA"
    # Ni cuentas ni claves de más.
    assert Usuario.objects.count() == 3 and len(mail.outbox) == 1 and len(plantel.sustituciones) == 1


def test_si_el_correo_falla_el_anterior_no_sale(escena, plantel, monkeypatch):
    def caido(*args):
        raise OSError

    with monkeypatch.context() as caida:
        caida.setattr(correo, "enviar_clave_temporal", caido)
        assert escena.pedir().status_code == 503
    assert escena.rosa.pk in plantel.administradores() and escena.luis().estado_cuenta == "PENDIENTE"
    assert escena.pedir().status_code == 200 and plantel.administradores() == [escena.luis().pk]


def test_repetir_una_hecha_responde_lo_mismo_sin_repetirla(escena, plantel):
    primera = escena.pedir()
    for cuerpo in ({}, {"nuevo_usuario_id": escena.luis().pk}):
        assert escena.pedir(**cuerpo).json() == primera.json()
    assert len(plantel.sustituciones) == len(mail.outbox) == 1


def test_repetirla_con_la_clave_vencida_envia_otra(escena, plantel):
    escena.pedir()
    luis = escena.luis()
    Usuario.objects.filter(pk=luis.pk).update(expira_temporal=timezone.now() - timedelta(seconds=1))
    assert escena.pedir(nuevo_usuario_id=luis.pk).status_code == 200
    assert len(mail.outbox) == 2 and escena.luis().expira_temporal > timezone.now()
    assert len(plantel.sustituciones) == 1


def test_un_conflicto_real_no_se_confunde_con_una_repeticion(escena, plantel):
    otra = escena.otra(membresia={})
    assert escena.pedir().status_code == 200
    # Rosa ya salió, pero su lugar no lo tomó esta persona.
    respuesta = escena.pedir(persona={**LUIS, "correo": "eva@example.com", "cedula": "0102030400"})
    assert respuesta.json()["error"]["detalles"] == {"motivo": "anterior_no_es_administrador"}
    ajena = escena.otra("ajena@example.com", membresia={"activa": False})
    respuesta = escena.pedir(nuevo_usuario_id=ajena.pk)
    assert respuesta.json()["error"]["detalles"] == {"motivo": "anterior_no_es_administrador"}
    assert sorted(plantel.administradores()) == sorted([otra.pk, escena.luis().pk])


def test_si_otra_peticion_la_completo_a_la_vez_tambien_es_exito(escena, plantel):
    otra = escena.otra(membresia={"activa": False})

    def gana_otra():
        plantel.poner(otra.pk)
        plantel.poner(escena.rosa.pk, activa=False)

    plantel.justo_antes["sustituir"] = gana_otra
    assert escena.pedir(nuevo_usuario_id=otra.pk).status_code == 200


def test_si_el_anterior_sale_por_otra_via_a_la_vez_es_conflicto(escena, plantel):
    otra = escena.otra(membresia={"activa": False})
    plantel.justo_antes["sustituir"] = lambda: plantel.poner(escena.rosa.pk, activa=False)
    respuesta = escena.pedir(nuevo_usuario_id=otra.pk)
    assert respuesta.json()["error"]["detalles"] == {"motivo": "anterior_no_es_administrador"}


@pytest.mark.parametrize("quien", ["nueva", "admin"])
def test_un_bloqueo_a_mitad_de_camino_detiene_el_cambio(quien, escena, plantel, monkeypatch):
    """La cuenta se comprueba otra vez, con su fila bloqueada, justo antes del cambio."""
    otra = escena.otra(membresia={"activa": False})
    victima = otra if quien == "nueva" else escena.admin
    original = altas.activar_cuenta
    Usuario.objects.filter(pk=otra.pk).update(contrasena_temporal=True, expira_temporal=timezone.now())

    def activar_y_bloquear(usuario_id):
        original(usuario_id)
        Usuario.objects.filter(pk=victima.pk).update(estado_cuenta="BLOQUEADA", estado_previo="ACTIVA")

    monkeypatch.setattr(altas, "activar_cuenta", activar_y_bloquear)
    respuesta = escena.pedir(nuevo_usuario_id=otra.pk)
    if quien == "nueva":
        assert escena.rechazada(respuesta, "cuenta_nueva_bloqueada")
    else:
        assert rechazo(respuesta) == "TOKEN_INVALIDO" and plantel.sustituciones == []


# --- Quién puede ser el nuevo ---


@pytest.mark.parametrize("estado, motivo", [
    ("BLOQUEADA", "cuenta_nueva_bloqueada"), ("PENDIENTE", "cuenta_nueva_pendiente"),
])
def test_una_cuenta_que_no_puede_entrar_no_toma_el_plantel(estado, motivo, escena):
    otra = escena.otra(membresia={"activa": False}, estado=estado)
    assert escena.rechazada(escena.pedir(nuevo_usuario_id=otra.pk), motivo)
    otra.refresh_from_db()
    assert otra.estado_cuenta == estado and mail.outbox == []


@pytest.mark.parametrize("membresia", [{"rol": "PADRE"}, {"institucion_id": 8}, None])
def test_una_cuenta_con_otro_rol_o_sin_ninguno(membresia, escena):
    otra = escena.otra(membresia=membresia, temporal=True, enrolada=False)
    Usuario.objects.filter(pk=otra.pk).update(expira_temporal=timezone.now())
    assert escena.rechazada(escena.pedir(nuevo_usuario_id=otra.pk), "cuenta_con_otro_rol")
    # Se descarta antes de enviarle una clave.
    assert mail.outbox == []


def test_ni_un_admin_sistema_ni_la_misma_cuenta(escena):
    assert escena.rechazada(escena.pedir(nuevo_usuario_id=escena.admin.pk), "cuenta_con_otro_rol")
    assert escena.rechazada(escena.pedir(persona={**LUIS, "correo": ADMIN}), "cuenta_con_otro_rol")
    assert escena.rechazada(escena.pedir(nuevo_usuario_id=escena.rosa.pk), "misma_cuenta")
    assert escena.rechazada(escena.pedir(persona={**LUIS, "correo": CORREO.upper()}), "misma_cuenta")


def test_el_correo_de_otra_persona_no_le_da_el_plantel(escena, plantel):
    padre = escena.otra(LUIS["correo"], membresia={"rol": "PADRE", "cedula": LUIS["cedula"]})
    assert escena.rechazada(escena.pedir(), "persona_en_conflicto")
    # Tampoco si es administrador del plantel, pero con otra cédula.
    plantel.filas = [f for f in plantel.filas if f.usuario_id != padre.pk]
    plantel.poner(padre.pk)
    plantel.cedulas[padre.pk] = "otra"
    assert escena.rechazada(escena.pedir(), "persona_en_conflicto")


def test_una_cedula_ocupada_deja_la_cuenta_sin_clave_y_se_puede_corregir(escena, plantel):
    plantel.cedulas[999] = LUIS["cedula"]
    assert escena.rechazada(escena.pedir(), "persona_en_conflicto")
    assert escena.luis().estado_cuenta == "PENDIENTE" and mail.outbox == []
    del plantel.cedulas[999]
    assert escena.pedir().status_code == 200


# --- Quién puede ser el anterior ---


@pytest.mark.parametrize("membresia", [{"rol": "PADRE"}, {"institucion_id": 8}, {"activa": False}, None])
def test_el_anterior_debe_ser_administrador_activo_de_ese_plantel(membresia, escena, plantel):
    otra = escena.otra(membresia=membresia)
    assert escena.rechazada(escena.pedir(otra.pk), "anterior_no_es_administrador")
    # Se comprueba antes de crear nada.
    assert plantel.hechas == [] and not Usuario.objects.filter(correo="luis@example.com").exists()


@pytest.mark.parametrize("estado, previo", [("PENDIENTE", ""), ("BLOQUEADA", "PENDIENTE")])
def test_un_plantel_sin_aprobar_no_se_abre_por_esta_via(estado, previo, escena, plantel):
    Usuario.objects.filter(pk=escena.rosa.pk).update(
        institucion_postulada_id=7, estado_cuenta=estado, estado_previo=previo
    )
    assert escena.rechazada(escena.pedir(), "plantel_sin_aprobar") and plantel.hechas == []


def test_el_primer_administrador_de_un_plantel_aprobado_si_se_sustituye(escena):
    Usuario.objects.filter(pk=escena.rosa.pk).update(institucion_postulada_id=7)
    assert escena.pedir().status_code == 200


def test_una_cuenta_que_no_existe(escena, plantel):
    for falta in (999, 10**30):
        assert fallo(escena.pedir(falta)) == (404, "CUENTA_NO_ENCONTRADA")
    assert fallo(escena.pedir(nuevo_usuario_id=999)) == (404, "CUENTA_NO_ENCONTRADA")
    assert plantel.hechas == []


# --- Candado, cuerpo y registros ---


def test_una_sustitucion_a_la_vez_por_plantel(escena, plantel, redis_falso):
    redis_falso.set("sustitucion:7", "otra-peticion", ex=120)
    assert escena.rechazada(escena.pedir(), "sustitucion_en_curso")
    # No suelta el candado de la otra.
    assert redis_falso.get("sustitucion:7") == "otra-peticion" and plantel.hechas == []
    redis_falso.datos.pop("sustitucion:7")
    assert escena.pedir().status_code == 200 and redis_falso.get("sustitucion:7") is None


def test_un_fallo_tambien_suelta_el_candado(escena, plantel, redis_falso):
    plantel.cortes["membresias"] = "antes"
    assert escena.pedir().status_code == 503 and redis_falso.get("sustitucion:7") is None


def test_sin_redis_no_empieza_y_si_cae_al_final_no_cambia_el_resultado(escena, plantel, redis_falso, monkeypatch):
    def caido(*args, **kwargs):
        raise redis.ConnectionError

    with monkeypatch.context() as caida:
        caida.setattr(redis_falso, "set", caido)
        assert escena.pedir().status_code == 503 and plantel.hechas == []
    monkeypatch.setattr(redis_falso, "eval", caido)
    assert escena.pedir().status_code == 200


@pytest.mark.parametrize("cuerpo", [
    {"institucion_id": 7}, {"persona": LUIS, "nuevo_usuario_id": 2}, {"nuevo_usuario_id": 0}, {"nuevo_usuario_id": 2**63},
    {"nuevo_usuario_id": None}, {"persona": None}, {"persona": {}}, {"persona": {**LUIS, "cedula": "1710034066"}},
    {"persona": {**LUIS, "correo": "x"}}, {"persona": {**LUIS, "rol": "ADMIN_SISTEMA"}},
    {"persona": LUIS, "rol": "ADMIN_SISTEMA"}, {"persona": LUIS, "institucion_id": 0},
    {"persona": LUIS, "institucion_id": None}, {"persona": LUIS, "actor_id": 9},
])
def test_un_cuerpo_invalido_no_cambia_nada(cuerpo, escena, plantel):
    assert fallo(escena.pedir(**cuerpo)) == (400, "SOLICITUD_INVALIDA")
    assert plantel.hechas == [] and Usuario.objects.count() == 2


def test_ni_los_registros_ni_la_respuesta_llevan_datos_de_la_persona(escena, eventos, caplog):
    caplog.set_level(logging.DEBUG)
    respuesta = escena.pedir()
    clave = next(p for p in mail.outbox[0].body.split() if len(p.strip(".")) == altas.LARGO_CLAVE).strip(".")
    escena.pedir(persona={**LUIS, "cedula": "0102030400"})
    escrito = caplog.text + str(eventos) + respuesta.content.decode()
    datos = [LUIS["correo"], "luis@example.com", LUIS["cedula"], "Vera", "991234567", clave]
    assert [d for d in datos if d in escrito] == []
