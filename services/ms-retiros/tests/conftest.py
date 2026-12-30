"""Los otros servicios se simulan en el nivel HTTP: así también se prueban los puertos."""
import json
import re
import time
import uuid
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import jwt
import pytest
import redis
import urllib3
from django.conf import settings
from django.utils import timezone
from rest_framework.test import APIClient

from retiros import antirrepeticion, avisos, consumo, copias, puertos, vigencia
from shared import jwt_auth
from shared.jwt_plazos import VIDA_ACCESS_SEGUNDOS

PLANTEL, OTRO_PLANTEL = 1, 2
PADRE, OTRO_PADRE, FIJO, OTRO_FIJO = 10, 11, 77, 78
ESTUDIANTE, CURSO = 5, 3
# Hermano de ESTUDIANTE: otro curso, con la misma hora de salida.
HERMANO, OTRO_CURSO = 6, 4
GUARDIA, PUERTA, OTRA_PUERTA = 90, 7, 8
# 1x1 PNG. La ficha simulada lo manda también para el titular; la puerta no usa esa copia.
FOTO_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
# Otra imagen, la que identidades devuelve para el padre. Distinta, para no confundirla con la ficha.
FOTO_PADRE = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
# Autorizaciones que conoce el ms-cuidadores simulado.
DEL_PADRE, DEL_FIJO, DE_OTRO_FIJO, TEMPORAL = 100, 101, 102, 103
DEL_PADRE_HERMANO, DEL_FIJO_HERMANO = 110, 111
CUENTA = 500  # `sub` del JWT si no se indica otro
ECUADOR = ZoneInfo("America/Guayaquil")
SESIONES = "/api/v1/retiros/sesiones/"
ESTATICOS = "/api/v1/retiros/pases/estaticos/"


def local(hora: str, dia: str = "2027-01-11", zona=ECUADOR) -> datetime:
    """Instante a esa hora del plantel. El 11 de enero de 2027 es lunes."""
    return datetime.fromisoformat(f"{dia}T{hora}").replace(tzinfo=zona)


class RedisFalso:
    def __init__(self):
        self.datos, self.plazos, self.caido = {}, {}, False

    def _exigir(self):
        if self.caido:
            raise redis.ConnectionError("sin conexión")

    def exists(self, clave):
        self._exigir()
        return clave in self.datos

    def get(self, clave):
        self._exigir()
        return self.datos.get(clave)

    def set(self, clave, valor, ex=None):
        self._exigir()
        self.datos[clave], self.plazos[clave] = valor, ex

    def pipeline(self, transaction):
        assert transaction
        return LoteFalso(self)


class LoteFalso:
    """Solo el conjunto ordenado de los rechazos por puerta. El Redis real se prueba en test_concurrencia."""

    def __init__(self, servidor):
        self.servidor, self.resultados = servidor, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def zremrangebyscore(self, clave, _desde, hasta):
        filas = self.servidor.datos.get(clave, {})
        self.servidor.datos[clave] = {k: v for k, v in filas.items() if v > hasta}
        self.resultados.append(None)

    def zadd(self, clave, nuevos):
        self.servidor.datos[clave].update(nuevos)
        self.resultados.append(len(nuevos))

    def zcard(self, clave):
        self.resultados.append(len(self.servidor.datos[clave]))

    def expire(self, clave, segundos):
        self.servidor.plazos[clave] = segundos
        self.resultados.append(True)

    def execute(self):
        self.servidor._exigir()
        return self.resultados


class Red:
    """Responde como los tres servicios. Cambie sus atributos para simular cada caso."""

    def __init__(self):
        self.peticiones = []
        self.caidos = set()
        self.respuestas = {}  # servicio -> (código, cuerpo) forzado
        self.plantel = {
            "id": PLANTEL, "estado": "ACTIVA", "zona_horaria": "America/Guayaquil", "holgura_minutos": 30,
            "hora_apertura_qr": "06:00:00", "duracion_anticipada_minutos": 20, "margen_previo_minutos": 15,
        }
        self.curso = {"id": CURSO, "institucion_id": PLANTEL, "hora_salida": "13:00:00", "activo": True}
        self.puertas = {
            PUERTA: {"id": PUERTA, "institucion_id": PLANTEL, "nombre": "Principal", "activa": True},
            OTRA_PUERTA: {"id": OTRA_PUERTA, "institucion_id": PLANTEL, "nombre": "Lateral", "activa": True},
        }
        self.guardia = {
            "id": GUARDIA,
            "telefono": "0999999999",
            "membresia": {
                "institucion_id": PLANTEL, "rol": "GUARDIA", "estado": "ACTIVA", "puerta_id": PUERTA,
                "hora_inicio": "07:00:00", "hora_fin": "18:00:00", "dias_semana": [1, 2, 3, 4, 5],
            },
        }
        self.estudiante = {
            "id": ESTUDIANTE, "institucion_id": PLANTEL, "curso_id": CURSO, "hora_salida_especial": None,
            "estado": "ACTIVO",
        }
        self.estudiantes_extra = {}
        self.otro_curso = {**self.curso, "id": OTRO_CURSO}
        self.hermano = {**self.estudiante, "id": HERMANO, "curso_id": OTRO_CURSO}
        self.solicitantes = {}  # autorización -> perfil del padre que la pidió; si falta, PADRE
        self.foto_padre = {"contenido": FOTO_PADRE, "tipo": "image/png"}
        self.foto_padre_caida = False
        self.foto_padre_estado = None
        self.padre_caido = False
        self.padre_estado = None
        self.retencion_dias = 90
        self.retencion_caida = False
        self.sin_vinculo = set()
        self.autorizaciones = {
            DEL_PADRE_HERMANO: self._autorizacion(
                DEL_PADRE_HERMANO, 50, "FIJO", PADRE, es_titular=True, estudiante_id=HERMANO
            ),
            DEL_FIJO_HERMANO: self._autorizacion(DEL_FIJO_HERMANO, 51, "FIJO", FIJO, estudiante_id=HERMANO),
            DEL_PADRE: self._autorizacion(DEL_PADRE, 50, "FIJO", PADRE, es_titular=True),
            DEL_FIJO: self._autorizacion(DEL_FIJO, 51, "FIJO", FIJO),
            DE_OTRO_FIJO: self._autorizacion(DE_OTRO_FIJO, 52, "FIJO", OTRO_FIJO),
            TEMPORAL: self._autorizacion(
                TEMPORAL, 53, "TEMPORAL", None, fecha_inicio="2027-01-11", fecha_fin="2027-01-13"
            ),
        }

    @staticmethod
    def _autorizacion(
        pk, cuidador_id, tipo, perfil_id, *, es_titular=False, fecha_inicio=None, fecha_fin=None,
        estudiante_id=ESTUDIANTE,
    ):
        return {
            "autorizacion_id": pk, "institucion_id": PLANTEL, "estudiante_id": estudiante_id,
            "cuidador_id": cuidador_id, "tipo": tipo, "es_titular": es_titular, "perfil_id": perfil_id,
            "estado": "APROBADA", "fecha_inicio": fecha_inicio, "fecha_fin": fecha_fin,
            "puede_retirar": True, "motivo": "VIGENTE",
        }

    def request(self, metodo, url, *, fields, headers, timeout, redirect):
        assert (metodo, redirect) == ("GET", False)
        servicio, ruta = re.fullmatch(r"http://([\w-]+):8000(/.*)", url).groups()
        self.peticiones.append(SimpleNamespace(servicio=servicio, ruta=ruta, cabeceras=headers))
        if servicio in self.caidos:
            raise urllib3.exceptions.ConnectTimeoutError()
        codigo, cuerpo = self.respuestas.get(servicio) or self._responder(ruta, fields, headers)
        datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode()
        return SimpleNamespace(status=codigo, data=datos)

    def _responder(self, ruta, fields, headers):
        partes = ruta.strip("/").split("/")[2:]
        fields = fields or {}
        if partes[:2] == ["cuidadores", "internos"]:
            assert headers["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
            if len(partes) < 5 or partes[2] != "autorizaciones":
                return 404, {"detalle": "no"}
            fila = self.autorizaciones.get(int(partes[3]))
            if fila is None or str(fila["institucion_id"]) != fields.get("institucion_id"):
                return 404, {"detalle": "no"}
            if partes[4] == "verificacion":
                padre = self.solicitantes.get(int(partes[3]), PADRE)
                return 200, {**fila, "solicitada_por_perfil_id": padre}
            if partes[4] == "ficha":
                return 200, self._ficha_quien(fila)
            return 404, {"detalle": "no"}
        if partes[:2] == ["estudiantes", "internos"]:
            assert headers["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
            if len(partes) >= 4 and partes[3] == "ficha" and fields.get("institucion_id") == str(PLANTEL):
                estudiante_id = int(partes[2])
                if estudiante_id == self.estudiante["id"]:
                    return 200, self._ficha_estudiante()
                extra = self.estudiantes_extra.get(estudiante_id)
                return (200, extra) if extra else (404, {"detalle": "no"})
            return 404, {"detalle": "no"}
        if partes[:2] == ["identidades", "internos"]:
            assert headers["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
            if len(partes) == 5 and partes[2] == "padres" and partes[4] == "foto-documento" and partes[3].isdigit():
                return self._foto_padre(int(partes[3]), fields)
            if len(partes) == 4 and partes[2] == "padres" and partes[3].isdigit():
                return self._cuenta_padre(int(partes[3]), fields)
            return 404, {"detalle": "no"}
        if partes[:2] == ["instituciones", "internos"]:
            assert headers["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
            if self.retencion_caida:
                raise urllib3.exceptions.ConnectTimeoutError()
            if len(partes) == 4 and partes[3] == "retencion" and partes[2].isdigit() and int(partes[2]) == PLANTEL:
                return 200, {
                    "retencion_foto_entrega_dias": self.retencion_dias,
                    "zona_horaria": self.plantel["zona_horaria"],
                }
            return 404, {"detalle": "La institución no existe."}
        # Las demás rutas usan el JWT de la persona y nunca el token interno.
        assert "X-Internal-Service-Token" not in headers
        quien = jwt.decode(headers["Authorization"].removeprefix("Bearer "), options={"verify_signature": False})
        if partes[0] == "identidades" and partes[1:] == ["mi-perfil"]:
            return (200, self.guardia) if quien["perfil_id"] == str(GUARDIA) else (404, {})
        if partes[0] == "cuidadores":
            # La ven el padre que la pidió y el fijo autorizado, como en ms-cuidadores.
            fila, padre = self.autorizaciones[int(partes[2])], self.solicitantes.get(int(partes[2]), PADRE)
            visible = quien["perfil_id"] in (str(padre), str(fila["perfil_id"]))
            return (200, {"solicitada_por_perfil_id": padre}) if visible else (404, {})
        if partes == ["estudiantes"]:
            if quien["perfil_id"] != str(PADRE):
                return 403, {}
            if fields.get("page") not in (None, "1"):
                return 200, {"count": 0, "next": None, "previous": None, "results": []}
            filas = []
            for fila in (self.estudiante, self.hermano, *self.estudiantes_extra.values()):
                if not isinstance(fila, dict) or "id" not in fila:
                    continue
                if fila["id"] in self.sin_vinculo:
                    continue
                filas.append({"id": fila["id"], "institucion_id": fila["institucion_id"]})
            return 200, {"count": len(filas), "next": None, "previous": None, "results": filas}
        if partes[0] == "estudiantes" and len(partes) > 1 and partes[1].isdigit():
            # Como hoy en ms-estudiantes: el fijo recibe 403. Sin vínculo vigente, también.
            estudiante_id = int(partes[1])
            if quien["perfil_id"] != str(PADRE) or estudiante_id in self.sin_vinculo:
                return 403, {}
            if estudiante_id == HERMANO:
                return 200, self.hermano
            if estudiante_id == ESTUDIANTE:
                return 200, self.estudiante
            extra = self.estudiantes_extra.get(estudiante_id)
            return (200, extra) if extra else (404, {})
        if partes[0] == "instituciones" and len(partes) > 2 and partes[1] == "puertas":
            puerta = self.puertas.get(int(partes[2]))
            return (200, puerta) if puerta else (404, {})
        if partes[1] == "mi-institucion":
            return 200, self.plantel
        return 200, self.otro_curso if partes[2] == str(OTRO_CURSO) else self.curso

    def _cuenta_padre(self, perfil_id, fields):
        """La ruta real también trae cédula y nombres. El productor no debe copiarlos."""
        if self.padre_caido:
            raise urllib3.exceptions.ConnectTimeoutError()
        if self.padre_estado:
            return self.padre_estado, {"detalle": "no"}
        if fields.get("institucion_id") != str(PLANTEL) or perfil_id != PADRE:
            return 404, {"detalle": "El perfil no es un padre activo de ese plantel."}
        return 200, {
            "perfil_id": perfil_id,
            "usuario_id": CUENTA,
            "cedula": "1710034065",
            "nombres": "Ana",
            "apellidos": "Paz",
        }

    def _foto_padre(self, perfil_id, fields):
        if self.foto_padre_caida:
            raise urllib3.exceptions.ConnectTimeoutError()
        if self.foto_padre_estado:
            return self.foto_padre_estado, {"detalle": "No se pudo leer la foto del documento."}
        if fields.get("institucion_id") != str(PLANTEL) or perfil_id != PADRE or self.foto_padre is None:
            return 404, {"detalle": "El perfil no es un padre activo de ese plantel."}
        return 200, self.foto_padre

    def _ficha_quien(self, fila):
        # El titular también «envía» foto: la puerta no la usa. La del padre sale de identidades.
        return {
            "autorizacion_id": fila["autorizacion_id"], "institucion_id": fila["institucion_id"],
            "estudiante_id": fila["estudiante_id"], "cuidador_id": fila["cuidador_id"],
            "es_titular": fila["es_titular"], "nombres": "Ana", "apellidos": "Paz",
            "numero_documento": "1710034065", "telefono": "0991111111", "correo": "ana@example.com",
            "foto_documento": {"contenido": FOTO_PNG, "tipo": "image/png"},
        }

    def _ficha_estudiante(self):
        return {
            "id": self.estudiante["id"], "institucion_id": self.estudiante["institucion_id"],
            "nombres": "Luis", "apellidos": "Paz", "numero_documento": "1750044063",
            "estado": self.estudiante["estado"], "curso_id": self.estudiante["curso_id"],
            "hora_salida_especial": self.estudiante["hora_salida_especial"],
            "foto_documento": None if self.estudiante.get("sin_foto") else {"contenido": FOTO_PNG, "tipo": "image/png"},
            "telefono": "0992222222", "fecha_nacimiento": "2016-08-20",
        }


@pytest.fixture(autouse=True)
def red(monkeypatch):
    puertos.reiniciar_cortacircuitos()
    falsa = Red()
    monkeypatch.setattr(puertos, "_pool", lambda: falsa)
    return falsa


@pytest.fixture(autouse=True)
def redis_falso(monkeypatch):
    falso = RedisFalso()
    monkeypatch.setattr(jwt_auth, "_redis", falso)
    monkeypatch.setattr(copias, "_redis", falso)
    monkeypatch.setattr(antirrepeticion, "_redis", falso)
    monkeypatch.setattr(vigencia, "_redis", falso)
    return falso


@pytest.fixture(autouse=True)
def bus(monkeypatch):
    """Lo que se habría enviado a RabbitMQ, sin hilos: `bus.alertas` y `bus.auditoria`."""
    enviado = SimpleNamespace(alertas=[], auditoria=[])

    def publicar(cola, evento):
        assert cola == "alertas.actividad_sospechosa"
        enviado.alertas.append(json.loads(json.dumps(evento)))

    monkeypatch.setattr(avisos, "publicar", publicar)
    monkeypatch.setattr(avisos, "publicar_evento_auditoria", lambda **evento: enviado.auditoria.append(evento))
    monkeypatch.setattr(avisos._ejecutor, "submit", lambda funcion, *args, **kwargs: funcion(*args, **kwargs))
    return enviado


@pytest.fixture
def fijo_visible(monkeypatch):
    """Puerto simulado: ms-estudiantes como si ya atendiera al cuidador fijo."""

    def obtener(self, *, institucion_id, estudiante_id):
        assert institucion_id == PLANTEL and estudiante_id in (ESTUDIANTE, HERMANO)
        return puertos.Estudiante(curso_id=CURSO, hora_salida_especial=None, activo=True)

    monkeypatch.setattr(puertos.Estudiantes, "obtener", obtener)


@pytest.fixture
def reloj(monkeypatch):
    """`reloj(instante)` fija la hora del servidor. Empieza a las 12:00 del plantel."""

    def fijar(instante):
        monkeypatch.setattr(timezone, "now", lambda: instante)

    fijar(local("12:00"))
    return fijar


def cliente(rol="PADRE", perfil_id=PADRE, institucion_id=PLANTEL, **claims) -> APIClient:
    ahora = int(time.time())
    contenido = {
        "sub": str(CUENTA), "perfil_id": str(perfil_id), "rol": rol, "institucion_id": institucion_id,
        "token_type": "access", "jti": str(uuid.uuid4()), "iat": ahora, "exp": ahora + VIDA_ACCESS_SEGUNDOS,
        "step_up": False, **claims,
    }
    api = APIClient()
    token = jwt.encode(contenido, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def abrir(quien=None, *autorizacion_ids, modalidad="NORMAL", **extra):
    cuerpo = {"autorizacion_ids": autorizacion_ids or [DEL_PADRE], "modalidad": modalidad, **extra}
    return (quien or cliente()).post(SESIONES, cuerpo, format="json")


def rotar(sesion_id, quien=None):
    return (quien or cliente()).post(f"{SESIONES}{sesion_id}/rotar/")


def estatico(quien=None, autorizacion_id=TEMPORAL, **extra):
    return (quien or cliente()).post(ESTATICOS, {"autorizacion_id": autorizacion_id, **extra}, format="json")


VALIDAR = "/api/v1/retiros/validar/"


def guardia(**extra):
    return cliente("GUARDIA", GUARDIA, **extra)


def validar(token, puerta_id=PUERTA, quien=None):
    return (quien or guardia()).post(VALIDAR, {"token": token, "puerta_id": puerta_id}, format="json")


def escanear(codigo, *, puerta_id=PUERTA, asignada=PUERTA, institucion_id=PLANTEL):
    """Consume como lo hará BE-3.4: con el guardia del JWT y su puerta ya consultada."""
    guardia = SimpleNamespace(id="900", perfil_id=str(GUARDIA), rol="GUARDIA", institucion_id=institucion_id)
    token = jwt.encode({"perfil_id": str(GUARDIA)}, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")
    return consumo.consumir(
        guardia, codigo, puerta_id=puerta_id, puerta_asignada_id=asignada, deps=puertos.conectar(token)
    )


def instante(texto: str) -> datetime:
    return datetime.fromisoformat(texto)
