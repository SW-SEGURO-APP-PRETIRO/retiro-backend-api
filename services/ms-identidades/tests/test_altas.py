"""Alta de padre y de guardia con clave temporal (BE-1.8), con dobles de ms-auth y del almacén."""
import json
import socket
import threading
import time
from datetime import time as hora
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from rest_framework.test import APIClient

from identidades import almacen, altas, cuentas_auth
from identidades.errores import ServicioNoDisponible
from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import ConflictoMembresia
from shared.fotos_documento import MAX_FOTO_BYTES, descifrar_foto_documento
from tests.conftest import OTRO_PLANTEL, PLANTEL, cedula, crear_membresia, crear_perfil
from tests.test_api import cliente, redis_falso  # noqa: F401

pytestmark = pytest.mark.django_db
# `redis_falso` es autouse: basta con importarla. pyflakes no lee `noqa`, pero sí `__all__`.
__all__ = ["redis_falso"]

PADRES = "/api/v1/identidades/padres/"
GUARDIAS = "/api/v1/identidades/guardias/"
CORREO = "nuevo.padre@example.com"
CUENTA = 500
MARCA = "ubicacion-secreta"


# --- Dobles ---


class CuentasDoble:
    def __init__(self):
        self.llamadas = []
        self.fallos = {}
        self.usuario_id = CUENTA
        self.al_activar = None

    def crear(self, correo):
        self.llamadas.append(("crear", correo))
        if "crear" in self.fallos:
            raise self.fallos["crear"]
        return self.usuario_id

    def activar(self, usuario_id):
        self.llamadas.append(("activar", usuario_id))
        if self.al_activar:
            self.al_activar(usuario_id)
        if "activar" in self.fallos:
            raise self.fallos["activar"]


class AlmacenEspia(almacen.AlmacenEnMemoria):
    def __init__(self):
        super().__init__()
        self.guardadas, self.eliminadas = [], []

    def guardar(self, clave, datos):
        self.guardadas.append(clave)
        super().guardar(clave, datos)

    def eliminar(self, clave):
        self.eliminadas.append(clave)
        super().eliminar(clave)


@pytest.fixture(autouse=True)
def dobles():
    yield
    cuentas_auth.usar(None)
    almacen.usar(None)


@pytest.fixture
def auth():
    doble = CuentasDoble()
    cuentas_auth.usar(doble)
    return doble


@pytest.fixture
def fotos():
    doble = AlmacenEspia()
    almacen.usar(doble)
    return doble


# --- Datos ---


def imagen(formato="PNG", ancho=200, alto=200) -> bytes:
    """Imagen en memoria con metadatos, para comprobar que se quitan."""
    salida = BytesIO()
    opciones = {}
    if formato == "PNG":
        info = PngInfo()
        info.add_text("GPS", MARCA)
        opciones["pnginfo"] = info
    elif formato == "JPEG":
        exif = Image.Exif()
        exif[0x010E] = MARCA
        opciones["exif"] = exif
    Image.new("RGB", (ancho, alto), (10, 120, 200)).save(salida, format=formato, **opciones)
    return salida.getvalue()


def persona(numero=20, **cambios):
    datos = {"correo": CORREO, "cedula": cedula(numero), "nombres": "Luis", "apellidos": "Mora"}
    return {**datos, **cambios}


def formulario(foto=None, nombre="cedula.png", **cambios):
    contenido = imagen() if foto is None else foto
    return {**persona(**cambios), "foto_documento": SimpleUploadedFile(nombre, contenido, "image/png")}


def guardia(**cambios):
    datos = {"puerta_id": 3, "hora_inicio": "07:00", "hora_fin": "14:00", "dias_semana": [1, 2, 3, 4, 5]}
    return persona(**{**datos, **cambios})


def alta_de_padre(api=None, **cambios):
    return (api or cliente()).post(PADRES, formulario(**cambios), format="multipart")


def alta_de_guardia(api=None, **cambios):
    return (api or cliente()).post(GUARDIAS, guardia(**cambios), format="json")


def nada_guardado(fotos=None):
    assert not PerfilPersona.objects.filter(usuario_id=CUENTA).exists()
    assert not MembresiaInstitucion.objects.filter(usuario_id=CUENTA).exists()
    if fotos is not None:
        assert fotos.objetos == {}


# --- Alta correcta ---


@pytest.mark.parametrize("formato, magia", [("PNG", b"\x89PNG"), ("JPEG", b"\xff\xd8\xff")])
def test_alta_de_padre_guarda_la_foto_cifrada_y_sin_metadatos(admin, auth, fotos, formato, magia):
    subida = imagen(formato)
    assert MARCA.encode() in subida
    respuesta = alta_de_padre(foto=subida, telefono="0991234567")
    assert respuesta.status_code == 201

    perfil = PerfilPersona.objects.get(usuario_id=CUENTA)
    assert perfil.foto_documento_key.startswith("identidades/padres/")
    assert (perfil.cedula, perfil.nombres, perfil.telefono) == (cedula(20), "Luis", "0991234567")
    assert list(fotos.objetos) == [perfil.foto_documento_key]
    cifrada = fotos.objetos[perfil.foto_documento_key]
    assert cifrada != subida and not cifrada.startswith(magia)
    clara, _ = descifrar_foto_documento(cifrada)
    assert clara.startswith(magia) and clara != subida and MARCA.encode() not in clara
    with Image.open(BytesIO(clara)) as abierta:
        assert (abierta.format, abierta.size) == (formato, (200, 200))

    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    assert (membresia.rol, membresia.estado, membresia.institucion_id) == ("PADRE", "ACTIVA", PLANTEL)


def test_respuesta_del_padre_no_trae_claves_ni_correo(admin, auth, fotos):
    respuesta = alta_de_padre()
    cuerpo = respuesta.json()
    assert cuerpo["clave_temporal"] == "ENVIADA"
    assert set(cuerpo) == {
        "usuario_id", "perfil_id", "nombres", "apellidos", "id", "institucion_id", "rol", "puerta_id", "hora_inicio",
        "hora_fin", "dias_semana", "estado", "asignada_en", "clave_temporal",
    }
    texto = respuesta.content.decode()
    for secreto in (CORREO, cedula(20), "identidades/padres/", "contrasena", "password"):
        assert secreto not in texto


def test_primero_crea_la_cuenta_y_al_final_la_activa(admin, auth, fotos):
    estado_al_activar = []
    auth.al_activar = lambda usuario_id: estado_al_activar.append(
        MembresiaInstitucion.objects.filter(usuario_id=usuario_id).exists()
    )
    assert alta_de_padre().status_code == 201
    assert auth.llamadas == [("crear", CORREO), ("activar", CUENTA)]
    # Al activar, el perfil y la membresía ya estaban guardados.
    assert estado_al_activar == [True]


def test_alta_de_guardia_con_puerta_y_jornada_sin_foto(admin, auth, fotos):
    respuesta = alta_de_guardia(dias_semana=[5, 1, 3])
    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert (cuerpo["rol"], cuerpo["puerta_id"], cuerpo["clave_temporal"]) == ("GUARDIA", 3, "ENVIADA")
    assert (cuerpo["hora_inicio"], cuerpo["hora_fin"], cuerpo["dias_semana"]) == ("07:00:00", "14:00:00", [1, 3, 5])
    assert PerfilPersona.objects.get(usuario_id=CUENTA).foto_documento_key == ""
    assert fotos.guardadas == []
    assert auth.llamadas == [("crear", CORREO), ("activar", CUENTA)]


@pytest.mark.parametrize(
    "cambios, campo",
    [
        ({"puerta_id": None}, "puerta_id"),
        ({"hora_inicio": None}, "hora_inicio"),
        ({"hora_fin": None}, "hora_fin"),
        ({"dias_semana": []}, "dias_semana"),
        ({"hora_fin": "07:00"}, "hora_fin"),
        ({"hora_fin": "06:00"}, "hora_fin"),
        ({"dias_semana": [1, 1]}, "dias_semana"),
        ({"dias_semana": [0]}, "dias_semana"),
        ({"dias_semana": [8]}, "dias_semana"),
    ],
)
def test_jornada_invalida_responde_400_sin_llamar_a_ms_auth(admin, auth, fotos, cambios, campo):
    respuesta = alta_de_guardia(**cambios)
    assert respuesta.status_code == 400
    assert campo in respuesta.json()
    assert auth.llamadas == []
    nada_guardado()


def test_guardia_sin_ningun_campo_de_jornada_responde_400(admin, auth):
    respuesta = cliente().post(GUARDIAS, persona(), format="json")
    assert respuesta.status_code == 400
    assert {"puerta_id", "hora_inicio", "hora_fin", "dias_semana"} <= set(respuesta.json())
    assert auth.llamadas == []


# --- Permisos ---


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
@pytest.mark.parametrize(
    "claims",
    [
        {"step_up": False},
        {"rol": "PADRE"},
        {"rol": "GUARDIA"},
        {"rol": "CUIDADOR_FIJO"},
        {"rol": "ADMIN_SISTEMA", "institucion_id": None},
        {"usuario_id": 11},
    ],
    ids=["sin_step_up", "padre", "guardia", "cuidador", "admin_sistema", "admin_inactivo"],
)
def test_sin_permiso_responde_403_sin_llamar_a_ms_auth(admin, auth, fotos, enviar, claims):
    crear_membresia(11, "ADMIN_ESCOLAR", estado="INACTIVA")
    assert enviar(cliente(**claims)).status_code == 403
    assert auth.llamadas == []
    assert fotos.guardadas == []
    nada_guardado(fotos)


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
def test_sin_token_responde_401(auth, fotos, enviar):
    assert enviar(APIClient()).status_code == 401
    assert auth.llamadas == []


@pytest.mark.parametrize("enviar, rol", [(alta_de_padre, "PADRE"), (alta_de_guardia, "GUARDIA")])
def test_el_cuerpo_no_cambia_plantel_rol_ni_cuenta(admin, auth, fotos, enviar, rol):
    respuesta = enviar(institucion_id=OTRO_PLANTEL, usuario_id=999, **{"rol": "ADMIN_ESCOLAR"})
    assert respuesta.status_code == 201
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    assert (membresia.institucion_id, membresia.rol) == (PLANTEL, rol)
    assert not MembresiaInstitucion.objects.filter(usuario_id=999).exists()


# --- Foto ---


@pytest.mark.parametrize(
    "contenido",
    [
        b"",
        imagen(ancho=199),
        imagen(alto=199),
        imagen("GIF"),
        b"\x89PNG\r\n\x1a\n" + b"no es una imagen",
        imagen() + b"\0" * MAX_FOTO_BYTES,
    ],
    ids=["vacia", "ancho_199", "alto_199", "gif", "cabecera_falsa", "mas_de_5mb"],
)
def test_foto_invalida_responde_400_sin_llamar_a_ms_auth(admin, auth, fotos, contenido):
    respuesta = alta_de_padre(foto=contenido)
    assert respuesta.status_code == 400
    assert "foto_documento" in respuesta.json()
    assert auth.llamadas == []
    assert fotos.guardadas == []
    nada_guardado()


def test_sin_foto_responde_400_sin_llamar_a_ms_auth(admin, auth, fotos):
    respuesta = cliente().post(PADRES, persona(), format="multipart")
    assert respuesta.status_code == 400
    assert "foto_documento" in respuesta.json()
    assert auth.llamadas == []


def test_json_en_la_ruta_del_padre_responde_415(admin, auth, fotos):
    assert cliente().post(PADRES, persona(), format="json").status_code == 415
    assert auth.llamadas == []


# --- Cédula ---


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
def test_cedula_invalida_responde_400(admin, auth, fotos, enviar):
    respuesta = enviar(cedula="1700000000")
    assert respuesta.status_code == 400
    assert "cedula" in respuesta.json()
    assert auth.llamadas == []


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
def test_cedula_de_otra_persona_responde_409_sin_llamar_a_ms_auth(admin, auth, fotos, enviar):
    crear_perfil(30, cedula=cedula(20))
    assert enviar().status_code == 409
    assert auth.llamadas == []
    assert fotos.guardadas == []


def test_cedula_de_un_padre_activo_con_otro_correo_responde_409_y_deja_la_cuenta_pendiente(admin, auth, fotos):
    # Límite conocido, documentado en el README del servicio: `crear` ya se llamó, así que en ms-auth
    # queda una cuenta PENDIENTE sin perfil. Aquí no se guarda nada ni se activa.
    crear_perfil(30, cedula=cedula(20), foto_documento_key="identidades/padres/previa")
    crear_membresia(30, "PADRE")
    assert alta_de_padre().status_code == 409
    nada_guardado(fotos)
    assert auth.llamadas == [("crear", CORREO)]


# --- Fallos de ms-auth ---


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
@pytest.mark.parametrize(
    "fallo, codigo",
    [(ConflictoMembresia("El correo ya tiene una cuenta."), 409), (ServicioNoDisponible(), 503)],
    ids=["correo_en_uso", "ms_auth_caido"],
)
def test_si_ms_auth_no_crea_la_cuenta_no_se_guarda_nada(admin, auth, fotos, enviar, fallo, codigo):
    auth.fallos["crear"] = fallo
    respuesta = enviar()
    assert respuesta.status_code == codigo
    assert set(respuesta.json()) == {"detalle"}
    assert auth.llamadas == [("crear", CORREO)]
    assert fotos.guardadas == []
    nada_guardado(fotos)


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
def test_si_activar_falla_el_alta_queda_y_repetirla_reenvia_la_clave(admin, auth, fotos, enviar):
    auth.fallos["activar"] = ServicioNoDisponible()
    primera = enviar()
    assert primera.status_code == 503
    assert primera.json() == {"detalle": altas.ClaveNoEnviada.mensaje}
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    assert PerfilPersona.objects.filter(usuario_id=CUENTA).count() == 1
    guardadas = list(fotos.guardadas)

    auth.fallos.clear()
    auth.llamadas.clear()
    segunda = enviar()
    assert segunda.status_code == 200
    assert (segunda.json()["id"], segunda.json()["clave_temporal"]) == (membresia.pk, "ENVIADA")
    assert auth.llamadas == [("crear", CORREO), ("activar", CUENTA)]
    assert MembresiaInstitucion.objects.filter(usuario_id=CUENTA).count() == 1
    assert fotos.guardadas == guardadas
    assert set(fotos.objetos) == set(guardadas)


def alta_pendiente(auth):
    auth.fallos["activar"] = ServicioNoDisponible()
    assert alta_de_padre().status_code == 503
    auth.fallos.clear()
    auth.llamadas.clear()


def test_repetir_con_otra_cedula_responde_409_sin_activar(admin, auth, fotos):
    alta_pendiente(auth)
    respuesta = alta_de_padre(numero=21)
    assert respuesta.status_code == 409
    # Con otra cédula el mensaje es el genérico: no confirma que haya un alta guardada.
    assert respuesta.json() == {"detalle": "El correo ya está registrado con otros datos."}
    assert auth.llamadas == [("crear", CORREO)]
    assert PerfilPersona.objects.get(usuario_id=CUENTA).cedula == cedula(20)
    assert len(fotos.objetos) == 1


def test_repetir_con_otro_rol_responde_409(admin, auth, fotos):
    alta_pendiente(auth)
    assert alta_de_guardia().status_code == 409
    assert alta_de_guardia(numero=21).status_code == 409
    assert ("activar", CUENTA) not in auth.llamadas
    assert list(MembresiaInstitucion.objects.filter(usuario_id=CUENTA).values_list("rol", flat=True)) == ["PADRE"]


def test_repetir_desde_otro_plantel_responde_409(admin, auth, fotos):
    alta_pendiente(auth)
    crear_membresia(12, "ADMIN_ESCOLAR", institucion_id=OTRO_PLANTEL)
    otro = cliente(usuario_id=12, institucion_id=OTRO_PLANTEL)
    assert alta_de_padre(otro).status_code == 409
    assert alta_de_padre(otro, numero=21).status_code == 409
    assert ("activar", CUENTA) not in auth.llamadas
    assert not MembresiaInstitucion.objects.filter(usuario_id=CUENTA, institucion_id=OTRO_PLANTEL).exists()


OTROS_DATOS = {"detalle": "Esta alta ya está guardada con otros datos. Repítala con los mismos datos."}


@pytest.mark.parametrize(
    "cambios", [{"nombres": "Pedro"}, {"apellidos": "Paz"}, {"telefono": "0991234567"}],
    ids=["nombres", "apellidos", "telefono"],
)
def test_repetir_padre_con_otros_datos_responde_409_sin_activar(admin, auth, fotos, cambios):
    alta_pendiente(auth)
    respuesta = alta_de_padre(**cambios)
    assert respuesta.status_code == 409
    assert respuesta.json() == OTROS_DATOS
    assert auth.llamadas == [("crear", CORREO)]
    perfil = PerfilPersona.objects.get(usuario_id=CUENTA)
    assert (perfil.nombres, perfil.apellidos, perfil.telefono) == ("Luis", "Mora", "")
    assert len(fotos.guardadas) == 1 and len(fotos.objetos) == 1


@pytest.mark.parametrize(
    "cambios",
    [{"puerta_id": 4}, {"hora_inicio": "08:00"}, {"hora_fin": "15:00"}, {"dias_semana": [1, 2, 3]}],
    ids=["puerta", "hora_inicio", "hora_fin", "dias"],
)
def test_repetir_guardia_con_otra_jornada_responde_409_sin_activar(admin, auth, cambios):
    auth.fallos["activar"] = ServicioNoDisponible()
    assert alta_de_guardia().status_code == 503
    auth.fallos.clear()
    auth.llamadas.clear()
    respuesta = alta_de_guardia(**cambios)
    assert respuesta.status_code == 409
    assert respuesta.json() == OTROS_DATOS
    assert auth.llamadas == [("crear", CORREO)]
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    assert (membresia.puerta_id, membresia.hora_inicio, membresia.hora_fin) == (3, hora(7), hora(14))
    assert membresia.dias_semana == "1,2,3,4,5"


@pytest.mark.parametrize(
    "enviar, primero, repetido",
    [
        (alta_de_padre, {}, {}),
        (alta_de_padre, {}, {"telefono": ""}),
        (alta_de_padre, {"telefono": "0991234567"}, {"telefono": "0991234567"}),
        (alta_de_guardia, {}, {"telefono": ""}),
        (alta_de_guardia, {}, {"dias_semana": [5, 4, 3, 2, 1]}),
    ],
    ids=["padre", "padre_telefono_vacio", "padre_con_telefono", "guardia_telefono_vacio", "dias_en_otro_orden"],
)
def test_repetir_con_los_mismos_datos_responde_200(admin, auth, fotos, enviar, primero, repetido):
    auth.fallos["activar"] = ServicioNoDisponible()
    assert enviar(**primero).status_code == 503
    auth.fallos.clear()
    auth.llamadas.clear()
    assert enviar(**repetido).status_code == 200
    assert auth.llamadas == [("crear", CORREO), ("activar", CUENTA)]


# --- Fallos al guardar ---


def test_si_falla_la_base_se_borra_la_foto_subida(admin, auth, fotos):
    # La cuenta ya tiene un rol activo en otro plantel: lo detecta `exigir_rol_unico` al guardar.
    crear_membresia(CUENTA, "CUIDADOR_FIJO", institucion_id=OTRO_PLANTEL)
    assert alta_de_padre().status_code == 409
    assert len(fotos.guardadas) == 1
    assert fotos.eliminadas == fotos.guardadas
    assert fotos.objetos == {}
    assert not PerfilPersona.objects.filter(usuario_id=CUENTA).exists()
    assert ("activar", CUENTA) not in auth.llamadas


def test_almacen_sin_configurar_responde_503_sin_llamar_a_ms_auth(admin, auth):
    almacen.usar(almacen.AlmacenSinConfigurar())
    assert alta_de_padre().status_code == 503
    nada_guardado()
    assert auth.llamadas == []


def test_sin_fernet_key_responde_503_sin_llamar_a_ms_auth(admin, auth, fotos, settings):
    settings.FERNET_KEY = ""
    assert alta_de_padre().status_code == 503
    assert auth.llamadas == []
    assert fotos.guardadas == []
    nada_guardado()


@pytest.mark.parametrize("llave", ["no-es-una-llave", "A" * 10, "ñ" * 44])
def test_fernet_key_mal_formada_responde_503_sin_llamar_a_ms_auth(admin, auth, fotos, settings, llave):
    settings.FERNET_KEY = llave
    respuesta = alta_de_padre()
    assert respuesta.status_code == 503
    assert set(respuesta.json()) == {"detalle"}
    assert auth.llamadas == []
    assert fotos.guardadas == []
    nada_guardado()


def test_el_guardia_no_necesita_fernet_ni_almacen(admin, auth, settings):
    settings.FERNET_KEY = ""
    almacen.usar(almacen.AlmacenSinConfigurar())
    assert alta_de_guardia().status_code == 201


# --- Auditoría ---


@pytest.fixture
def eventos(monkeypatch):
    publicados = []
    monkeypatch.setattr(altas, "publicar_evento_auditoria", lambda **evento: publicados.append(evento))
    return publicados


@pytest.mark.parametrize("enviar, rol", [(alta_de_padre, "PADRE"), (alta_de_guardia, "GUARDIA")])
def test_publica_membresia_creada_solo_al_confirmar(
    admin, auth, fotos, eventos, django_capture_on_commit_callbacks, enviar, rol
):
    with django_capture_on_commit_callbacks() as pendientes:
        assert enviar().status_code == 201
    assert eventos == []
    for confirmar in pendientes:
        confirmar()
    membresia = MembresiaInstitucion.objects.get(usuario_id=CUENTA)
    [evento] = eventos
    assert (evento["tipo"], evento["categoria"], evento["institucion_id"]) == ("membresia.creada", "OPERATIVA", PLANTEL)
    assert evento["actor_id"] == 10 and type(evento["actor_id"]) is int
    assert evento["detalle"] == {"membresia_id": membresia.pk, "usuario_id": CUENTA, "rol": rol}


def test_no_publica_si_el_alta_falla(admin, auth, fotos, eventos, django_capture_on_commit_callbacks):
    crear_membresia(CUENTA, "CUIDADOR_FIJO", institucion_id=OTRO_PLANTEL)
    with django_capture_on_commit_callbacks(execute=True):
        assert alta_de_padre().status_code == 409
    assert eventos == []


def test_el_servicio_devuelve_si_la_membresia_es_nueva(admin, auth, fotos):
    datos = {
        "correo": CORREO, "cedula": cedula(20), "nombres": "Luis", "apellidos": "Mora",
        "puerta_id": 3, "hora_inicio": hora(7), "hora_fin": hora(14), "dias_semana": [1],
    }
    primera, creada = altas.alta_guardia(admin, **datos)
    segunda, repetida = altas.alta_guardia(admin, **datos)
    assert (creada, repetida) == (True, False)
    assert primera.pk == segunda.pk


# --- Cliente HTTP de ms-auth ---


class MsAuthFalso(ThreadingHTTPServer):
    respuesta = (200, b"{}")
    demora = 0.0

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Manejador)
        self.peticiones = []

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/"

    def handle_error(self, request, client_address):
        pass  # El cliente cierra antes cuando vence el tiempo.


class Manejador(BaseHTTPRequestHandler):
    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.peticiones.append((self.path, dict(self.headers), json.loads(cuerpo)))
        time.sleep(self.server.demora)
        estado, datos = self.server.respuesta
        self.send_response(estado)
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def log_message(self, *args):
        pass


@pytest.fixture
def servidor():
    falso = MsAuthFalso()
    hilo = threading.Thread(target=falso.serve_forever, daemon=True)
    hilo.start()
    yield falso
    falso.shutdown()
    falso.server_close()


def http(url, espera=2.0):
    return cuentas_auth.CuentasHttp(url, "token-de-prueba", espera)


def test_crear_manda_el_token_y_el_correo(servidor):
    servidor.respuesta = (201, b'{"usuario_id": 77}')
    assert http(servidor.url).crear(CORREO) == 77
    [(ruta, cabeceras, cuerpo)] = servidor.peticiones
    assert ruta == "/api/v1/auth/internos/cuentas/"
    assert cabeceras["X-Internal-Service-Token"] == "token-de-prueba"
    assert cabeceras["Content-Type"] == "application/json"
    assert cuerpo == {"correo": CORREO}


@pytest.mark.parametrize(
    "estado, datos, error",
    [
        (201, b'{"usuario_id": true}', ServicioNoDisponible),
        (201, b'{"usuario_id": 0}', ServicioNoDisponible),
        (201, b'{"usuario_id": "7"}', ServicioNoDisponible),
        (201, b"{}", ServicioNoDisponible),
        (201, b"[7]", ServicioNoDisponible),
        (201, b"<html>", ServicioNoDisponible),
        (200, b'{"usuario_id": 7}', ServicioNoDisponible),
        (302, b"", ServicioNoDisponible),
        (409, b"{}", ConflictoMembresia),
        (400, b"{}", ValidationError),
        (500, b"error", ServicioNoDisponible),
    ],
)
def test_crear_traduce_las_respuestas_de_ms_auth(servidor, estado, datos, error):
    servidor.respuesta = (estado, datos)
    with pytest.raises(error):
        http(servidor.url).crear(CORREO)
    assert len(servidor.peticiones) == 1  # sin reintentos


def test_activar_con_200(servidor):
    servidor.respuesta = (200, b"{}")
    assert http(servidor.url).activar(77) is None
    [(ruta, cabeceras, cuerpo)] = servidor.peticiones
    assert ruta == "/api/v1/auth/internos/cuentas/77/activar/"
    assert cabeceras["X-Internal-Service-Token"] == "token-de-prueba"
    assert cuerpo == {}


@pytest.mark.parametrize("estado, error", [(409, ConflictoMembresia), (503, ServicioNoDisponible)])
def test_activar_con_error(servidor, estado, error):
    servidor.respuesta = (estado, b"{}")
    with pytest.raises(error):
        http(servidor.url).activar(77)
    assert len(servidor.peticiones) == 1


@pytest.mark.parametrize("operacion, argumento", [("crear", CORREO), ("activar", 77)])
def test_ms_auth_que_no_responde_a_tiempo_es_503(servidor, operacion, argumento):
    servidor.demora = 0.6
    with pytest.raises(ServicioNoDisponible):
        getattr(http(servidor.url, espera=0.1), operacion)(argumento)
    assert len(servidor.peticiones) == 1


def test_conexion_rechazada_es_503():
    with socket.socket() as libre:
        libre.bind(("127.0.0.1", 0))
        puerto = libre.getsockname()[1]
    with pytest.raises(ServicioNoDisponible):
        http(f"http://127.0.0.1:{puerto}").crear(CORREO)


@pytest.mark.parametrize("url, token", [("", "t" * 32), ("http://ms-auth:8000", "")])
def test_sin_configurar_ms_auth_no_se_crean_cuentas(settings, url, token):
    settings.MS_AUTH_URL, settings.INTERNAL_SERVICE_TOKEN = url, token
    cuentas_auth.usar(None)
    cliente_auth = cuentas_auth.cuentas()
    assert isinstance(cliente_auth, cuentas_auth.CuentasSinConfigurar)
    with pytest.raises(ServicioNoDisponible):
        cliente_auth.crear(CORREO)
    with pytest.raises(ServicioNoDisponible):
        cliente_auth.activar(1)


def test_con_url_y_token_usa_el_cliente_http(settings):
    settings.MS_AUTH_URL, settings.INTERNAL_SERVICE_TOKEN = "http://ms-auth:8000", "t" * 32
    cuentas_auth.usar(None)
    assert isinstance(cuentas_auth.cuentas(), cuentas_auth.CuentasHttp)


def test_sin_minio_no_se_guardan_fotos(settings):
    settings.MINIO_ENDPOINT_URL = ""
    almacen.usar(None)
    with pytest.raises(ServicioNoDisponible):
        almacen.almacen().guardar("clave", b"datos")


@pytest.mark.parametrize("enviar", [alta_de_padre, alta_de_guardia])
def test_el_alta_devuelve_el_pk_del_perfil_creado(admin, auth, fotos, enviar):
    respuesta = enviar()
    assert respuesta.status_code == 201
    perfil = PerfilPersona.objects.get(usuario_id=CUENTA)
    assert respuesta.json()["perfil_id"] == perfil.pk != CUENTA


@pytest.mark.parametrize("error", [TimeoutError, OSError])
@pytest.mark.parametrize("operacion, argumento", [("crear", CORREO), ("activar", 77)])
def test_un_error_de_socket_sin_envolver_es_503(monkeypatch, error, operacion, argumento):
    cliente_auth = http("http://ms-auth:8000")

    def falla(*args, **kwargs):
        raise error("sin red")

    monkeypatch.setattr(cliente_auth._http, "request", falla)
    with pytest.raises(ServicioNoDisponible):
        getattr(cliente_auth, operacion)(argumento)
