"""Consulta, bloqueo y desbloqueo de cuentas por un ADMIN_SISTEMA (BE-1.10)."""
import logging
from datetime import timedelta

import pytest
import redis
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from cuentas import administracion, altas, sesiones
from cuentas.errores import SesionInvalida
from cuentas.models import Usuario
from shared import event_bus
from tests.conftest import CLAVE, CORREO, RUTA
from tests.test_sesiones import abrir, cola, firmar, leer, reautenticar, rechazo, vive  # noqa: F401

ADMIN = "admin@example.com"


@pytest.fixture
def administrador(abrir, enviar, reloj):  # noqa: F811
    """Crea un ADMIN_SISTEMA con sesión. Devuelve `(usuario, access normal, access con step_up)`."""

    def _administrador(email=ADMIN):
        usuario, codigo, tokens = abrir(email=email)
        # `abrir` ingresa antes de poner la marca: se reautentica ya como administrador del sistema.
        Usuario.objects.filter(pk=usuario.pk).update(es_admin_sistema=True)
        delicado = reautenticar(enviar, tokens, codigo()).json()["datos"]["access"]
        reloj.avanzar(30)
        return usuario, tokens["access"], delicado

    return _administrador


@pytest.fixture
def listar():
    def _listar(access=None, **filtros):
        cabecera = {"HTTP_AUTHORIZATION": f"Bearer {access}"} if access else {}
        return APIClient().get(f"{RUTA}cuentas/", filtros, **cabecera)

    return _listar


@pytest.fixture
def accion(enviar, cola, django_capture_on_commit_callbacks):  # noqa: F811
    """El aviso sale al confirmar. La prueba corre dentro de una transacción que no confirma."""

    def _accion(nombre, usuario_id, access, **cuerpo):
        with django_capture_on_commit_callbacks(execute=True):
            return enviar(f"cuentas/{usuario_id}/{nombre}", access=access, **cuerpo)

    return _accion


def estado(usuario) -> str:
    return Usuario.objects.get(pk=usuario.pk).estado_cuenta


def fallo(respuesta) -> tuple[int, str]:
    return respuesta.status_code, respuesta.json()["error"]["codigo"]


# --- Quién entra ---


def test_sin_un_access_vigente_no_entra_nadie(administrador, listar, accion, cuenta, reloj):
    _, normal, delicado = administrador()
    victima, _ = cuenta()
    for malo in (None, "x", firmar(normal, token_type="refresh")):
        assert rechazo(listar(malo)) == "TOKEN_INVALIDO"
        assert rechazo(accion("bloquear", victima.pk, malo)) == "TOKEN_INVALIDO"
    reloj.avanzar(300)
    assert rechazo(accion("bloquear", victima.pk, delicado)) == "TOKEN_INVALIDO"
    assert estado(victima) == "ACTIVA"


def test_otro_rol_no_entra_aunque_su_token_diga_admin(abrir, enviar, listar, accion, eventos):  # noqa: F811
    usuario, codigo, tokens = abrir()
    delicado = reautenticar(enviar, tokens, codigo()).json()["datos"]["access"]
    # Ni con un rol falso en un token bien firmado: manda la base.
    falso = firmar(delicado, rol="ADMIN_SISTEMA", institucion_id=None)
    for access in (delicado, falso):
        assert fallo(listar(access)) == (403, "PERMISO_DENEGADO")
        for nombre in ("bloquear", "desbloquear"):
            # 403 también con una cuenta que no existe: no sirve para averiguar ids.
            assert fallo(accion(nombre, 999, access)) == (403, "PERMISO_DENEGADO")
    ultimo = eventos[-1]
    assert (ultimo["tipo"], ultimo["resultado"], ultimo["actor_id"]) == ("auth.permiso_denegado", "FALLO", usuario.pk)
    assert ultimo["detalle"]["motivo"] == "no_es_admin_sistema"


@pytest.mark.parametrize("nombre", ["bloquear", "desbloquear"])
def test_sin_step_up_no_se_cambia_nada(nombre, administrador, accion, cuenta, eventos):
    _, normal, _ = administrador()
    victima, _ = cuenta(estado="ACTIVA" if nombre == "bloquear" else "BLOQUEADA")
    antes = estado(victima)
    assert fallo(accion(nombre, victima.pk, normal)) == (403, "REAUTENTICACION_REQUERIDA")
    assert estado(victima) == antes and eventos[-1]["detalle"]["motivo"] == "sin_step_up"


@pytest.mark.parametrize("corte", ["revocado", "BLOQUEADA", "PENDIENTE", "borrada"])
def test_un_access_firmado_no_basta(corte, administrador, listar, accion, cuenta):
    admin, normal, delicado = administrador()
    victima, _ = cuenta()
    if corte == "revocado":
        sesiones.revocar(admin.pk, sesiones.vigentes(admin.pk))
    elif corte == "borrada":
        Usuario.objects.filter(pk=admin.pk).delete()
    else:
        Usuario.objects.filter(pk=admin.pk).update(estado_cuenta=corte)
    assert rechazo(listar(normal)) == rechazo(accion("bloquear", victima.pk, delicado)) == "TOKEN_INVALIDO"
    assert estado(victima) == "ACTIVA"


def test_si_redis_no_responde_no_se_permite_nada(administrador, listar, accion, cuenta, redis_falso, monkeypatch):
    _, normal, delicado = administrador()
    victima, _ = cuenta()

    def caido(*args):
        raise redis.TimeoutError

    monkeypatch.setattr(redis_falso, "exists", caido)
    assert listar(normal).status_code == accion("bloquear", victima.pk, delicado).status_code == 503
    assert estado(victima) == "ACTIVA"


# --- Listado ---


def test_lista_por_estado_y_por_paginas(administrador, listar, cuenta):
    admin, normal, _ = administrador()
    Usuario.objects.bulk_create(
        Usuario(correo=f"p{n}@example.com", password_hash="x", estado_cuenta="PENDIENTE") for n in range(21)
    )
    respuesta = listar(normal)
    assert respuesta.status_code == 200 and respuesta["Cache-Control"] == "no-store"
    datos = respuesta.json()["datos"]
    assert (datos["total"], datos["pagina"], datos["paginas"], len(datos["cuentas"])) == (22, 1, 2, 20)
    assert datos["cuentas"][0] == {
        "usuario_id": admin.pk, "correo": ADMIN, "estado": "ACTIVA", "es_admin_sistema": True,
        "creado_en": timezone.localtime(admin.creado_en).isoformat(), "clave_temporal": None,
    }
    segunda = listar(normal, estado="PENDIENTE", pagina=2).json()["datos"]
    assert (segunda["total"], [c["correo"] for c in segunda["cuentas"]]) == (21, ["p20@example.com"])
    vacia = listar(normal, estado="BLOQUEADA").json()["datos"]
    assert (vacia["total"], vacia["cuentas"]) == (0, [])


@pytest.mark.parametrize(
    "filtro", [
        {"rol": "OTRO"}, {"institucion_id": 0}, {"institucion_id": "x"}, {"institucion_id": 2**63}, {"estado": "OTRO"},
        {"pagina": 0}, {"pagina": "x"}, {"rol": ""}, {"institucion_id": ""}, {"estado": " "}, {"plantel": 7},
    ]
)
def test_un_filtro_que_no_se_puede_cumplir_no_se_ignora(filtro, administrador, listar):
    _, normal, _ = administrador()
    assert fallo(listar(normal, **filtro)) == (400, "SOLICITUD_INVALIDA")


def test_muestra_la_clave_temporal_pendiente_y_nunca_la_clave(administrador, listar, cuenta):
    _, normal, _ = administrador()
    vigente, _ = cuenta(email="vigente@example.com", temporal=True, enrolada=False)
    vencida, _ = cuenta(email="vencida@example.com", temporal=True, enrolada=False)
    Usuario.objects.filter(pk=vencida.pk).update(expira_temporal=timezone.now() - timedelta(seconds=1))
    # Todavía no se le envió ninguna clave.
    sin_enviar = altas.crear_cuenta("nueva@example.com")
    respuesta = listar(normal)
    claves = {c["usuario_id"]: c["clave_temporal"] for c in respuesta.json()["datos"]["cuentas"]}
    vigente.refresh_from_db()
    assert claves[vigente.pk] == {
        "expira_en": timezone.localtime(vigente.expira_temporal).isoformat(), "vencida": False,
    }
    assert claves[vencida.pk]["vencida"] is True and claves[sin_enviar] is None
    texto = respuesta.content.decode()
    secretos = [CLAVE, "argon2", "hash", "totp"]
    for usuario in Usuario.objects.all():
        secretos += [usuario.password_hash, usuario.totp_secreto_cifrado]
    assert [s for s in secretos if s and s in texto] == []


# --- Bloquear ---


def test_bloquear_corta_el_acceso_avisa_y_queda_anotado(administrador, abrir, accion, cola, eventos):  # noqa: F811
    admin, _, delicado = administrador()
    victima, _, tokens = abrir()
    respuesta = accion("bloquear", victima.pk, delicado)
    assert respuesta.status_code == 200 and respuesta.json()["datos"] == {}
    assert estado(victima) == "BLOQUEADA" and not vive(tokens["access"]) and not vive(tokens["refresh"])
    ((nombre, evento),) = cola
    assert nombre == event_bus.COLA_REVOCACIONES_RETIROS
    assert (evento["tipo"], evento["usuario_id"], evento["actor_id"]) == ("cuenta.bloqueada", victima.pk, admin.pk)
    assert (eventos[-1]["tipo"], eventos[-1]["actor_id"]) == ("cuenta.bloqueada", admin.pk)


def test_nadie_se_bloquea_a_si_mismo(administrador, accion, cola, eventos):  # noqa: F811
    admin, _, delicado = administrador()
    # Tampoco si hay otro administrador.
    administrador("otro@example.com")
    assert fallo(accion("bloquear", admin.pk, delicado)) == (409, "CONFLICTO")
    assert estado(admin) == "ACTIVA" and cola == [] and vive(delicado)
    assert (eventos[-1]["resultado"], eventos[-1]["detalle"]["motivo"]) == ("FALLO", "cuenta_propia")


def test_dos_administradores_que_se_bloquean_no_dejan_el_sistema_en_cero(administrador, accion, cola):  # noqa: F811
    uno, _, de_uno = administrador()
    otro, _, de_otro = administrador("otro@example.com")
    # El segundo ya pasó la primera comprobación cuando el primero lo bloquea.
    administracion.autorizar(leer(de_otro), step_up=True)
    assert accion("bloquear", otro.pk, de_uno).status_code == 200
    with pytest.raises(SesionInvalida):
        administracion.bloquear(leer(de_otro), uno.pk)
    assert (estado(uno), estado(otro)) == ("ACTIVA", "BLOQUEADA") and len(cola) == 1


@pytest.mark.parametrize("nombre", ["bloquear", "desbloquear"])
def test_una_cuenta_inexistente_o_un_cuerpo_con_datos(nombre, administrador, accion, cuenta, cola):  # noqa: F811
    _, _, delicado = administrador()
    victima, _ = cuenta()
    for falta in (999, 10**30):
        assert fallo(accion(nombre, falta, delicado)) == (404, "CUENTA_NO_ENCONTRADA")
    assert fallo(accion(nombre, victima.pk, delicado, estado="ACTIVA")) == (400, "SOLICITUD_INVALIDA")
    assert estado(victima) == "ACTIVA" and cola == []


# --- Desbloquear ---


def test_desbloquear_devuelve_el_acceso_sin_revivir_sesiones(
    administrador, abrir, accion, ingresar, enviar, eventos, reloj  # noqa: F811
):
    admin, _, delicado = administrador()
    victima, codigo, tokens = abrir()
    accion("bloquear", victima.pk, delicado)
    assert ingresar(codigo()).status_code == 401
    respuesta = accion("desbloquear", victima.pk, delicado)
    assert respuesta.status_code == 200 and respuesta.json()["datos"] == {}
    assert (eventos[-1]["tipo"], eventos[-1]["actor_id"]) == ("cuenta.desbloqueada", admin.pk)
    assert rechazo(enviar("refresh", refresh=tokens["refresh"])) == "TOKEN_INVALIDO"
    # Sigue pidiendo su clave y su código de siempre.
    assert ingresar().status_code == 401 and ingresar(codigo()).status_code == 200


def test_si_redis_fallo_al_bloquear_los_tokens_no_reviven(
    administrador, abrir, accion, redis_falso, monkeypatch  # noqa: F811
):
    _, _, delicado = administrador()
    victima, _, tokens = abrir()

    def caido(*args):
        raise redis.ConnectionError

    with monkeypatch.context() as caida:
        caida.setattr(redis_falso, "hgetall", caido)
        assert accion("bloquear", victima.pk, delicado).status_code == 503
        # Sin Redis tampoco se desbloquea.
        assert accion("desbloquear", victima.pk, delicado).status_code == 503
    assert estado(victima) == "BLOQUEADA" and vive(tokens["access"])
    assert accion("desbloquear", victima.pk, delicado).status_code == 200
    assert not vive(tokens["access"]) and not vive(tokens["refresh"])


@pytest.mark.parametrize("actual", ["PENDIENTE", "ACTIVA"])
def test_solo_se_desbloquea_lo_bloqueado(actual, administrador, accion, cuenta):
    _, _, delicado = administrador()
    otra, _ = cuenta(estado=actual)
    assert fallo(accion("desbloquear", otra.pk, delicado)) == (409, "CONFLICTO")
    assert estado(otra) == actual


def test_una_pendiente_no_se_activa_por_bloquearla_y_desbloquearla(administrador, accion, cuenta, ingresar):
    """Si no, un postulante entraría sin que nadie apruebe su plantel."""
    _, _, delicado = administrador()
    postulante, _ = cuenta(estado="PENDIENTE", enrolada=False)
    # Repetir el bloqueo no pierde el estado anterior.
    for nombre in ("bloquear", "bloquear", "desbloquear"):
        assert accion(nombre, postulante.pk, delicado).status_code == 200
    assert estado(postulante) == "PENDIENTE" and ingresar().status_code == 401


def test_deshacer_la_aprobacion_de_una_bloqueada_la_deja_pendiente(administrador, accion, cuenta, eventos):
    _, _, delicado = administrador()
    postulante, _ = cuenta(enrolada=False)
    Usuario.objects.filter(pk=postulante.pk).update(institucion_postulada_id=7)
    accion("bloquear", postulante.pk, delicado)
    altas.desactivar_postulante(7, postulante.pk)
    assert estado(postulante) == "BLOQUEADA" and eventos[-1]["tipo"] == "cuenta.desactivada"
    accion("desbloquear", postulante.pk, delicado)
    assert estado(postulante) == "PENDIENTE"


def test_sin_estado_previo_queda_pendiente(administrador, accion, cuenta):
    _, _, delicado = administrador()
    antigua, _ = cuenta(estado="BLOQUEADA")
    assert accion("desbloquear", antigua.pk, delicado).status_code == 200 and estado(antigua) == "PENDIENTE"


def test_la_base_solo_acepta_un_estado_previo_en_una_bloqueada(cuenta):
    usuario, _ = cuenta()
    for cambio in ({"estado_previo": "ACTIVA"}, {"estado_cuenta": "BLOQUEADA", "estado_previo": "BLOQUEADA"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            Usuario.objects.filter(pk=usuario.pk).update(**cambio)


def test_no_se_escribe_ningun_dato_de_la_cuenta(administrador, abrir, listar, accion, eventos, cola, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    _, normal, delicado = administrador()
    victima, _, tokens = abrir()
    listar(normal)
    accion("bloquear", victima.pk, normal)
    accion("bloquear", victima.pk, delicado)
    accion("desbloquear", victima.pk, delicado)
    escrito = caplog.text + str(eventos) + str(cola)
    assert [s for s in (ADMIN, CORREO, CLAVE, normal, delicado, tokens["access"], tokens["refresh"]) if s in escrito] == []
