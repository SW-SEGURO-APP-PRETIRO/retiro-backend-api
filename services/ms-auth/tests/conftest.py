import time
from datetime import datetime, timedelta

import pyotp
import pytest
from django.contrib.auth.hashers import make_password
from django.utils import timezone
from rest_framework.test import APIClient

from cuentas import almacen, auditoria, correo, identidades, instituciones, totp
from cuentas.identidades import Contexto
from cuentas.models import Usuario
from tests import contrato

CORREO, CLAVE, NUEVA = "rosa@example.com", "tres gatos azules", "otra frase muy larga"
RUTA = "/api/v1/auth/"


class RedisFalso:
    def __init__(self):
        self.datos = {}

    def set(self, clave, valor, ex, nx=False):
        if nx and self.exists(clave):
            return None
        self.datos[clave] = (valor, time.time() + ex)
        return True

    def eval(self, guion, claves, clave, valor):
        """Solo conoce un guion: borrar una clave si todavía guarda ese valor."""
        assert "'del'" in guion and claves == 1
        if self.get(clave) == valor:
            del self.datos[clave]

    def get(self, clave):
        valor, vence = self.datos.get(clave, (None, 0))
        return valor if vence > time.time() else None

    def getdel(self, clave):
        valor = self.get(clave)
        self.datos.pop(clave, None)
        return valor

    def exists(self, clave):
        return int(self.get(clave) is not None)

    def hgetall(self, clave):
        return dict(self.get(clave) or {})

    def hset(self, clave, campo, valor):
        self.datos[clave] = ({**self.hgetall(clave), campo: valor}, float("inf"))

    def hdel(self, clave, *campos):
        restantes = {c: v for c, v in self.hgetall(clave).items() if c not in campos}
        self.datos[clave] = (restantes, self.datos.get(clave, (None, 0))[1])

    def expire(self, clave, segundos):
        self.datos[clave] = (self.datos[clave][0], time.time() + segundos)

    def pipeline(self):
        return self

    def execute(self):
        pass


class IdentidadesFalsas:
    datos = Contexto(perfil_id=45, rol="PADRE", institucion_id=7)

    def __init__(self):
        self.perfiles = {}

    def contexto(self, usuario_id, *, es_admin_sistema):
        return Contexto(perfil_id=1, rol="ADMIN_SISTEMA", institucion_id=None) if es_admin_sistema else self.datos

    def crear_perfil(self, *, usuario_id, institucion_id, rol, persona):
        self.perfiles[usuario_id] = (institucion_id, rol, persona["cedula"])

    def eliminar_perfil(self, usuario_id):
        self.perfiles.pop(usuario_id, None)


@pytest.fixture(autouse=True)
def redis_falso(monkeypatch):
    falso = RedisFalso()
    monkeypatch.setattr(almacen, "cliente", falso)
    return falso


@pytest.fixture(autouse=True)
def fuente(monkeypatch):
    falsa = IdentidadesFalsas()
    monkeypatch.setattr(identidades, "identidades", lambda: falsa)
    monkeypatch.setattr(instituciones, "nombre", {7: "Colegio Montebello"}.__getitem__)
    return falsa


@pytest.fixture(autouse=True)
def correo_inmediato(monkeypatch):
    monkeypatch.setattr(correo, "en_segundo_plano", lambda funcion, *args: funcion(*args))


@pytest.fixture(autouse=True)
def eventos(monkeypatch):
    """Lo que se envía a la bitácora. Las pruebas no confirman su transacción: se anota al momento."""
    enviados = []
    monkeypatch.setattr(auditoria, "en_segundo_plano", enviados.append)
    monkeypatch.setattr(auditoria.transaction, "on_commit", lambda funcion: funcion())
    return enviados


@pytest.fixture(autouse=True)
def respuestas_segun_el_contrato(monkeypatch):
    """Toda respuesta pública de cualquier prueba se compara con contracts/auth.openapi.json."""
    original = APIClient.generic

    def generic(self, method, path, *args, **kwargs):
        respuesta = original(self, method, path, *args, **kwargs)
        assert contrato.diferencias(method, path.split("?")[0], respuesta) == []
        return respuesta

    monkeypatch.setattr(APIClient, "generic", generic)


class Reloj:
    """Adelanta a la vez `time.time`, `timezone.now` y el reloj de PyJWT."""

    def __init__(self, monkeypatch):
        self.ahora = 1_800_000_000.0
        monkeypatch.setattr(time, "time", lambda: self.ahora)
        base = timezone.datetime.fromtimestamp(self.ahora, tz=timezone.get_default_timezone())
        inicio = self.ahora
        monkeypatch.setattr(timezone, "now", lambda: base + timedelta(seconds=self.ahora - inicio))

        class FechaFalsa(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(self.ahora, tz=tz)

        monkeypatch.setattr("jwt.api_jwt.datetime", FechaFalsa)

    def avanzar(self, segundos):
        self.ahora += segundos


@pytest.fixture
def reloj(monkeypatch):
    return Reloj(monkeypatch)


@pytest.fixture
def cuenta(db, reloj):
    """Crea una cuenta y devuelve `(usuario, función que da el código TOTP actual)`."""

    def _cuenta(*, enrolada=True, temporal=False, estado="ACTIVA", email=CORREO):
        usuario = Usuario(
            correo=email, password_hash=make_password(CLAVE), estado_cuenta=estado, contrasena_temporal=temporal,
            expira_temporal=timezone.now() + timedelta(hours=72) if temporal else None,
        )
        secreto = totp.nuevo_secreto(usuario) if enrolada else pyotp.random_base32()
        usuario.totp_activo = enrolada
        usuario.save()
        return usuario, lambda pasos=0: pyotp.TOTP(secreto).generate_otp(int(reloj.ahora) // 30 + pasos)

    return _cuenta


@pytest.fixture
def enviar():
    api = APIClient()

    def _enviar(ruta, *, access=None, **cuerpo):
        cabecera = {"HTTP_AUTHORIZATION": f"Bearer {access}"} if access else {}
        return api.post(f"{RUTA}{ruta}/", cuerpo, format="json", **cabecera)

    return _enviar


@pytest.fixture
def ingresar(enviar):
    def _ingresar(codigo=None, clave=CLAVE, correo=CORREO):
        extra = {} if codigo is None else {"codigo_totp": codigo}
        return enviar("ingresar", correo=correo, contrasena=clave, **extra)

    return _ingresar
