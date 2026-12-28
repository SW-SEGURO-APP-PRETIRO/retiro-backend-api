"""Pruebas HTTP con tokens RS256 firmados, según contracts/jwt.md."""
import time
import uuid
from datetime import timedelta

import jwt
import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.utils import timezone
from rest_framework.test import APIClient

from cuidadores import autorizaciones, puertos
from cuidadores.autorizaciones import _crear, autorizar_titular
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from shared import jwt_auth
from shared.jwt_plazos import VIDA_ACCESS_SEGUNDOS, VIDA_STEP_UP_SEGUNDOS
from tests.conftest import OTRO_PLANTEL, PLANTEL, AlmacenEnMemoria, cedula, imagen

pytestmark = pytest.mark.django_db

URL = "/api/v1/cuidadores/autorizaciones/"
PADRE = 10
OTRO_PADRE = 11
PERFIL_FIJO = 77


class RedisFalso:
    def __init__(self):
        self.revocados = set()

    def exists(self, clave):
        return any(clave == jwt_auth.clave_jti_revocado(jti) for jti in self.revocados)


@pytest.fixture(autouse=True)
def redis_falso(monkeypatch):
    falso = RedisFalso()
    monkeypatch.setattr(jwt_auth, "_redis", falso)
    return falso


def cliente(rol="ADMIN_ESCOLAR", perfil_id=1, institucion_id=PLANTEL, step_up=True, claims=None):
    ahora = int(time.time())
    contenido = {
        "sub": "500",
        "perfil_id": str(perfil_id),
        "rol": rol,
        "institucion_id": institucion_id,
        "token_type": "access",
        "jti": str(uuid.uuid4()),
        "iat": ahora,
        "exp": ahora + (VIDA_STEP_UP_SEGUNDOS if step_up else VIDA_ACCESS_SEGUNDOS),
        "step_up": step_up,
        **(claims or {}),
    }
    token = jwt.encode(contenido, settings.TEST_JWT_PRIVATE_KEY, algorithm="RS256")
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return api


def padre(perfil_id=PADRE, **extra):
    return cliente(rol="PADRE", perfil_id=perfil_id, **extra)


def fila(numero=1, estado="APROBADA", tipo="FIJO", por=PADRE, estudiante_id=5, institucion_id=PLANTEL, **rango):
    perfil = PERFIL_FIJO + numero - 1 if tipo == "FIJO" and estado != "PENDIENTE" else None
    cuidador = Cuidador.objects.create(
        institucion_id=institucion_id, tipo=tipo, perfil_id=perfil, cedula=cedula(numero),
        nombres="Rosa", apellidos="Mena", foto_documento_key="clave-secreta",
    )
    if tipo == "FIJO":
        PropuestaFijo.objects.create(
            cuidador=cuidador, solicitada_por_perfil_id=por, nombres="Rosa", apellidos="Mena", estado="VALIDA",
            correo_huella="x", correo_cifrado="" if perfil else Fernet(settings.FERNET_KEY).encrypt(b"rosa@example.com").decode(),
        )
    return _crear(cuidador, estudiante_id, por, estado, **rango)


class Vinculos:
    def __init__(self, *perfiles):
        self.perfiles = perfiles

    def es_representante(self, *, institucion_id, perfil_id, estudiante_id):
        return institucion_id == PLANTEL and estudiante_id == 5 and perfil_id in self.perfiles


class Cuentas:
    def __init__(self, falla=False):
        self.falla = falla

    def crear_cuenta_fijo(self, **datos):
        if self.falla:
            raise puertos.ServicioNoDisponible("ms-auth no responde.")
        return PERFIL_FIJO


@pytest.fixture
def almacen(monkeypatch):
    falso = AlmacenEnMemoria()
    monkeypatch.setattr(puertos, "almacen", lambda: falso)
    return falso


@pytest.fixture
def vinculados(monkeypatch, almacen):
    tokens = []

    class Anotados(Vinculos):
        def __init__(self, token):
            super().__init__(PADRE)
            self.token = token

        def es_representante(self, **datos):
            tokens.append(self.token)
            return super().es_representante(**datos)

    def vinculos(token):
        return Anotados(token)

    monkeypatch.setattr(puertos, "vinculos", vinculos)
    return tokens


def foto(nombre="cedula.png"):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile(nombre, imagen(), "image/png")


def alta_fijo(numero=1, **cambios):
    return {"estudiante_id": 5, "cedula": cedula(numero), "nombres": "Rosa", "apellidos": "Mena",
            "correo": "rosa@example.com", "foto_documento": foto(), **cambios}


def alta_temporal(numero=1, **cambios):
    hoy = timezone.localdate().isoformat()
    return {"estudiante_id": 5, "cedula": cedula(numero), "nombres": "Rosa", "apellidos": "Mena",
            "fecha_inicio": hoy, "fecha_fin": hoy, "foto_documento": foto(), **cambios}


def ids(respuesta):
    assert respuesta.status_code == 200, respuesta.json()
    return [item["id"] for item in respuesta.json()["results"]]


# --- Autenticación y permisos ---


def test_sin_token_responde_401():
    respuesta = APIClient().get(URL)
    assert respuesta.status_code == 401
    assert set(respuesta.json()) == {"detalle"}


@pytest.mark.parametrize(
    "claims",
    [{"token_type": "refresh"}, {"exp": 1}, {"sub": "abc"}, {"perfil_id": "²"}, {"perfil_id": None}, {"perfil_id": 1}],
)
def test_token_invalido_responde_401(claims):
    assert cliente(claims=claims).get(URL).status_code == 401


def test_token_revocado_responde_401(redis_falso):
    redis_falso.revocados.add("cerrado")
    assert cliente(claims={"jti": "cerrado"}).get(URL).status_code == 401


@pytest.mark.parametrize(("rol", "plantel"), [("ADMIN_SISTEMA", None), ("GUARDIA", PLANTEL)])
def test_roles_sin_acceso_reciben_403(rol, plantel):
    pk = fila().pk
    api = cliente(rol=rol, institucion_id=plantel)
    respuestas = [
        api.get(URL),
        api.get(f"{URL}{pk}/"),
        api.post(f"{URL}{pk}/aprobar/"),
        api.post(f"{URL}{pk}/rechazar/"),
        api.post(f"{URL}{pk}/revocar/"),
        api.post(f"{URL}fijos/", alta_fijo(), format="multipart"),
        api.post(f"{URL}temporales/", alta_temporal(), format="multipart"),
    ]
    assert [r.status_code for r in respuestas] == [403] * 7


def test_un_padre_no_rechaza_y_un_fijo_solo_lee():
    pendiente, aprobada = fila(1, "PENDIENTE"), fila(2)
    fijo = cliente(rol="CUIDADOR_FIJO", perfil_id=PERFIL_FIJO + 1)
    assert padre().post(f"{URL}{pendiente.pk}/rechazar/").status_code == 403
    assert fijo.post(f"{URL}{aprobada.pk}/revocar/").status_code == 403


def test_leer_no_exige_step_up_y_modificar_si():
    pendiente, aprobada = fila(1, "PENDIENTE"), fila(2)
    api = cliente(step_up=False)
    assert len(ids(api.get(URL))) == 2
    assert api.get(f"{URL}{aprobada.pk}/").status_code == 200
    assert api.post(f"{URL}{pendiente.pk}/rechazar/").status_code == 403
    assert api.post(f"{URL}{aprobada.pk}/revocar/").status_code == 403
    assert padre(step_up=False).post(f"{URL}{aprobada.pk}/revocar/").status_code == 403


# --- Quién ve qué ---


def test_cada_rol_ve_solo_lo_suyo():
    mia = fila(1)
    ajena = fila(2, por=OTRO_PADRE)
    pendiente = fila(3, "PENDIENTE")
    otro_plantel = fila(1, institucion_id=OTRO_PLANTEL)
    casos = [
        (cliente(), {mia.pk, ajena.pk, pendiente.pk}),
        (padre(), {mia.pk, pendiente.pk}),
        (cliente(rol="CUIDADOR_FIJO", perfil_id=PERFIL_FIJO), {mia.pk}),
        (cliente(institucion_id=OTRO_PLANTEL), {otro_plantel.pk}),
    ]
    for api, esperadas in casos:
        assert set(ids(api.get(URL))) == esperadas
        for pk in (mia.pk, ajena.pk, pendiente.pk, otro_plantel.pk):
            assert api.get(f"{URL}{pk}/").status_code == (200 if pk in esperadas else 404)


def test_el_fijo_no_ve_solicitudes_pendientes_sobre_el():
    aprobada = fila(1)
    _crear(aprobada.cuidador, 6, OTRO_PADRE, "PENDIENTE")
    revocada = _crear(aprobada.cuidador, 7, OTRO_PADRE, "REVOCADO")
    api = cliente(rol="CUIDADOR_FIJO", perfil_id=PERFIL_FIJO)
    assert ids(api.get(URL)) == [revocada.pk, aprobada.pk]


def test_el_padre_ve_su_propio_pase():
    pase = autorizar_titular(
        institucion_id=PLANTEL, estudiante_id=5, perfil_id=PADRE, cedula=cedula(50), nombres="Luis", apellidos="Mena"
    )
    assert ids(padre().get(URL)) == [pase.pk]


# --- Listado y detalle ---


def test_filtros():
    pendiente = fila(1, "PENDIENTE")
    hoy = timezone.localdate()
    temporal = fila(2, tipo="TEMPORAL", estudiante_id=6, fecha_inicio=hoy, fecha_fin=hoy)
    api = cliente()
    assert ids(api.get(URL, {"estado": "PENDIENTE"})) == [pendiente.pk]
    assert ids(api.get(URL, {"tipo": "TEMPORAL"})) == [temporal.pk]
    assert ids(api.get(URL, {"estudiante_id": 6})) == [temporal.pk]
    assert ids(api.get(URL, {"estudiante_id": 6, "estado": "PENDIENTE"})) == []


@pytest.mark.parametrize(("campo", "valor"), [("estado", "OTRO"), ("tipo", "OTRO"), ("estudiante_id", "x")])
def test_filtro_invalido_responde_400(campo, valor):
    respuesta = cliente().get(URL, {campo: valor})
    assert respuesta.status_code == 400
    assert list(respuesta.json()) == [campo]


def test_paginacion_de_la_mas_reciente_a_la_mas_antigua(django_assert_num_queries):
    creadas = [fila(numero).pk for numero in range(1, 4)]
    with django_assert_num_queries(2):  # el total y la página: sin una consulta por cuidador
        respuesta = cliente().get(URL, {"page_size": 2})
    assert respuesta.json()["count"] == 3
    assert ids(respuesta) == creadas[:0:-1]
    assert cliente().get(URL, {"page": 9}).status_code == 404


def test_no_expone_datos_internos():
    aprobada = fila()
    lista = cliente().get(URL).json()["results"][0]
    detalle = cliente().get(f"{URL}{aprobada.pk}/").json()
    assert "cedula" not in lista["cuidador"]
    assert detalle["cuidador"]["cedula"] == cedula(1)
    assert "clave-secreta" not in str(detalle)
    assert aprobada.firma_hmac not in str(detalle)


def test_vigente():
    ayer = timezone.localdate() - timedelta(days=1)
    esperado = {
        fila(1).pk: True,
        fila(2, "PENDIENTE").pk: False,
        fila(3, tipo="TEMPORAL", fecha_inicio=ayer, fecha_fin=ayer).pk: False,
        fila(4, tipo="TEMPORAL", fecha_inicio=ayer, fecha_fin=timezone.localdate()).pk: True,
    }
    alterada = fila(5, "PENDIENTE")
    AutorizacionCuidador.objects.filter(pk=alterada.pk).update(estado="APROBADA")
    esperado[alterada.pk] = False
    assert {item["id"]: item["vigente"] for item in cliente().get(URL).json()["results"]} == esperado


# --- Rechazar y revocar ---


def test_rechazar():
    ruta = f"{URL}{fila(estado='PENDIENTE').pk}/rechazar/"
    largo = cliente().post(ruta, {"motivo_rechazo": "x" * 256}, format="json")
    assert (largo.status_code, list(largo.json())) == (400, ["motivo_rechazo"])
    respuesta = cliente().post(ruta, {"motivo_rechazo": "Documento ilegible"}, format="json")
    assert respuesta.status_code == 200
    assert (respuesta.json()["estado"], respuesta.json()["motivo_rechazo"]) == ("RECHAZADO", "Documento ilegible")
    assert cliente().post(ruta).status_code == 409


def test_rechazar_sin_motivo():
    assert cliente().post(f"{URL}{fila(estado='PENDIENTE').pk}/rechazar/").status_code == 200


def test_revocan_el_colegio_y_quien_la_solicito():
    for numero, api in enumerate((cliente(), padre()), start=1):
        ruta = f"{URL}{fila(numero).pk}/revocar/"
        respuesta = api.post(ruta)
        assert respuesta.status_code == 200
        assert (respuesta.json()["estado"], respuesta.json()["vigente"]) == ("REVOCADO", False)
        assert api.post(ruta).status_code == 409


def test_no_se_revoca_lo_ajeno(vinculados):
    pk = fila().pk
    assert padre(OTRO_PADRE).post(f"{URL}{pk}/revocar/").status_code == 404
    assert cliente(institucion_id=OTRO_PLANTEL).post(f"{URL}{pk}/revocar/").status_code == 404
    assert AutorizacionCuidador.objects.get().estado == "APROBADA"


def test_firma_alterada_responde_409():
    aprobada = fila()
    AutorizacionCuidador.objects.update(estudiante_id=99)
    respuesta = cliente().post(f"{URL}{aprobada.pk}/revocar/")
    assert respuesta.status_code == 409
    assert "integridad" in respuesta.json()["detalle"]


def test_solo_acepta_json():
    ruta = f"{URL}{fila(estado='PENDIENTE').pk}/rechazar/"
    assert cliente().post(ruta, {"motivo_rechazo": "x"}, format="multipart").status_code == 415


# --- Solicitar, crear y aprobar por HTTP ---


def test_el_padre_solicita_un_fijo_y_el_colegio_lo_aprueba(vinculados, almacen, monkeypatch):
    respuesta = padre().post(f"{URL}fijos/", alta_fijo(), format="multipart")
    assert respuesta.status_code == 201, respuesta.json()
    cuerpo = respuesta.json()
    assert (cuerpo["estado"], cuerpo["vigente"], cuerpo["cuidador"]["tipo"]) == ("PENDIENTE", False, "FIJO")
    assert "rosa@example.com" not in str(cuerpo)
    assert cuerpo["correo_registrado"] is None and cuerpo["datos_en_conflicto"] is None
    assert len(almacen.objetos) == 1 and len(vinculados) == 1  # con el JWT del padre

    monkeypatch.setattr(puertos, "cuentas", lambda token: Cuentas())
    aprobada = cliente().post(f"{URL}{cuerpo['id']}/aprobar/")
    assert aprobada.status_code == 200, aprobada.json()
    assert (aprobada.json()["estado"], aprobada.json()["vigente"]) == ("APROBADA", True)
    assert Cuidador.objects.get().perfil_id == PERFIL_FIJO


def test_el_padre_crea_un_temporal(vinculados):
    respuesta = padre().post(f"{URL}temporales/", alta_temporal(), format="multipart")
    assert respuesta.status_code == 201, respuesta.json()
    assert (respuesta.json()["estado"], respuesta.json()["vigente"]) == ("APROBADA", True)


def test_si_falla_la_cuenta_responde_503_y_queda_aprobada(vinculados, monkeypatch):
    pk = padre().post(f"{URL}fijos/", alta_fijo(), format="multipart").json()["id"]
    monkeypatch.setattr(puertos, "cuentas", lambda token: Cuentas(falla=True))
    respuesta = cliente().post(f"{URL}{pk}/aprobar/")
    assert respuesta.status_code == 503
    assert "quedó aprobada" in respuesta.json()["detalle"]
    monkeypatch.setattr(puertos, "cuentas", lambda token: Cuentas())
    assert cliente().post(f"{URL}{pk}/aprobar/").status_code == 200
    assert cliente().post(f"{URL}{pk}/aprobar/").status_code == 409


def test_sin_cuentas_configuradas_responde_503():
    pk = fila(estado="PENDIENTE").pk
    assert cliente().post(f"{URL}{pk}/aprobar/").status_code == 503


@pytest.mark.parametrize(
    ("campos", "campo"),
    [
        ({"correo": "no-es-correo"}, "correo"),
        ({"cedula": "1700000000"}, "cedula"),
        ({"foto_documento": "texto"}, "foto_documento"),
        ({"estudiante_id": "x"}, "estudiante_id"),
    ],
)
def test_datos_invalidos_responden_400(campos, campo, vinculados, almacen):
    respuesta = padre().post(f"{URL}fijos/", alta_fijo(**campos), format="multipart")
    assert respuesta.status_code == 400
    assert campo in respuesta.json()
    assert not Cuidador.objects.exists() and not almacen.objetos


def test_foto_que_no_es_png_responde_400(vinculados):
    jpg = alta_temporal(foto_documento=foto("cedula.jpg"))
    respuesta = padre().post(f"{URL}temporales/", jpg, format="multipart")
    assert (respuesta.status_code, list(respuesta.json())) == (400, ["foto_documento"])


def test_rango_invalido_responde_400(vinculados):
    manana = (timezone.localdate() + timedelta(days=7)).isoformat()
    respuesta = padre().post(f"{URL}temporales/", alta_temporal(fecha_fin=manana), format="multipart")
    assert (respuesta.status_code, list(respuesta.json())) == (400, ["fecha_fin"])


def test_sin_cupo_responde_409(vinculados):
    for numero in range(5):
        assert padre().post(f"{URL}temporales/", alta_temporal(numero), format="multipart").status_code == 201
    assert padre().post(f"{URL}temporales/", alta_temporal(9), format="multipart").status_code == 409


def test_sin_vinculo_responde_403(vinculados, almacen):
    respuesta = padre(OTRO_PADRE).post(f"{URL}fijos/", alta_fijo(), format="multipart")
    assert respuesta.status_code == 403
    assert not Cuidador.objects.exists() and not almacen.objetos


def test_sin_step_up_responden_403(vinculados, almacen):
    pendiente, vigente = fila(1, "PENDIENTE"), fila(2)
    api, admin = padre(step_up=False), cliente(step_up=False)
    respuestas = [
        api.post(f"{URL}fijos/", alta_fijo(3), format="multipart"),
        api.post(f"{URL}temporales/", alta_temporal(4), format="multipart"),
        admin.post(f"{URL}{pendiente.pk}/aprobar/"),
        api.post(f"{URL}{vigente.pk}/revocar/"),
        admin.post(f"{URL}{vigente.pk}/revocar/"),
    ]
    assert [r.status_code for r in respuestas] == [403] * 5
    assert vinculados == [] and not almacen.objetos
    assert [f.estado for f in AutorizacionCuidador.objects.order_by("pk")] == ["PENDIENTE", "APROBADA"]


def test_sin_ms_estudiantes_no_se_concede_el_vinculo(almacen):
    # Sin MS_ESTUDIANTES_URL el adaptador de producción falla cerrado.
    for ruta, datos in ((f"{URL}fijos/", alta_fijo()), (f"{URL}temporales/", alta_temporal())):
        respuesta = padre().post(ruta, datos, format="multipart")
        assert respuesta.status_code == 503
        assert "ms-estudiantes" in respuesta.json()["detalle"]
    otro = fila(por=OTRO_PADRE)
    assert padre().post(f"{URL}{otro.pk}/revocar/").status_code == 503
    assert not Cuidador.objects.exclude(pk=otro.cuidador_id).exists() and not almacen.objetos


def test_sin_almacen_configurado_responde_503(vinculados, monkeypatch):
    monkeypatch.setattr(puertos, "almacen", puertos.AlmacenSinConfigurar)
    assert padre().post(f"{URL}temporales/", alta_temporal(), format="multipart").status_code == 503
    assert not Cuidador.objects.exists()


def test_revoca_otro_representante_del_estudiante(monkeypatch):
    monkeypatch.setattr(puertos, "vinculos", lambda token: Vinculos(PADRE, OTRO_PADRE))
    respuesta = padre(OTRO_PADRE).post(f"{URL}{fila().pk}/revocar/")
    assert (respuesta.status_code, respuesta.json()["estado"]) == (200, "REVOCADO")


def test_revocar_publica_el_evento(monkeypatch, django_capture_on_commit_callbacks):
    publicados = []
    monkeypatch.setattr(autorizaciones.event_bus, "publicar", lambda cola, evento: publicados.append(evento))
    pk = fila().pk
    with django_capture_on_commit_callbacks(execute=True):
        assert cliente().post(f"{URL}{pk}/revocar/").status_code == 200
    assert [(e["tipo"], e["autorizacion_id"]) for e in publicados] == [("autorizacion.revocada", pk)]


# --- Pase del propio padre (ruta interna) ---

INTERNA = "/api/v1/cuidadores/internos/titulares/"
TITULAR = {"institucion_id": PLANTEL, "estudiante_id": 5, "perfil_id": PADRE}


def interno(token=None):
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token or settings.INTERNAL_SERVICE_TOKEN)
    return api


def test_ms_estudiantes_crea_el_pase_del_padre_sin_duplicar(padres):
    primera = interno().post(INTERNA, TITULAR, format="json")
    assert primera.status_code == 200, primera.json()
    cuerpo = primera.json()
    assert (cuerpo["estado"], cuerpo["vigente"], cuerpo["cuidador"]["es_titular"]) == ("APROBADA", True, True)
    assert interno().post(INTERNA, TITULAR, format="json").json()["id"] == cuerpo["id"]
    assert ids(padre().get(URL)) == [cuerpo["id"]]


@pytest.mark.parametrize("token", ["equivocado", ""])
def test_la_ruta_interna_exige_el_token_de_servicio(token):
    assert APIClient().post(INTERNA, TITULAR, format="json").status_code == 401
    api = APIClient()
    api.credentials(HTTP_X_INTERNAL_SERVICE_TOKEN=token)
    assert api.post(INTERNA, TITULAR, format="json").status_code == 401
    # Un JWT, aunque sea de un administrador, no sirve en la ruta interna.
    assert cliente().post(INTERNA, TITULAR, format="json").status_code == 401
    assert not Cuidador.objects.exists()


def test_sin_token_configurado_nadie_entra_a_la_ruta_interna(settings):
    settings.INTERNAL_SERVICE_TOKEN = ""
    assert interno("cualquiera").post(INTERNA, TITULAR, format="json").status_code == 401


def test_el_token_de_servicio_no_abre_las_demas_rutas():
    assert interno().get(URL).status_code == 401


@pytest.mark.parametrize("campo", ["institucion_id", "estudiante_id", "perfil_id"])
def test_la_ruta_interna_valida_los_datos(campo, padres):
    respuesta = interno().post(INTERNA, {**TITULAR, campo: 0}, format="json")
    assert (respuesta.status_code, list(respuesta.json())) == (400, [campo])
    assert padres.consultas == []
