"""Almacén de fotos en MinIO/S3 (`puertos.AlmacenS3`), sin MinIO: con un doble del cliente."""
import logging
from io import BytesIO

import pytest
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError

from cuidadores import puertos
from cuidadores.puertos import AlmacenS3, AlmacenSinConfigurar, ServicioNoDisponible
from tests.test_api import URL, alta_fijo, alta_temporal, padre, redis_falso, vinculados  # noqa: F401

__all__ = ["redis_falso", "vinculados"]

CLAVE = "instituciones/1/cuidadores/0123456789abcdef.fernet"
ERRORES = [
    ClientError({"Error": {"Code": "NoSuchBucket", "Message": f"no existe {CLAVE}"}}, "PutObject"),
    EndpointConnectionError(endpoint_url=f"http://minio:9000/{CLAVE}"),
    BotoCoreError(),
]


class ClienteFalso:
    def __init__(self, error=None):
        self.error, self.llamadas = error, []

    def put_object(self, **datos):
        self._llamar("put_object", datos)

    def delete_object(self, **datos):
        self._llamar("delete_object", datos)

    def get_object(self, **datos):
        self._llamar("get_object", datos)
        return {"Body": BytesIO(b"cifrado")}

    def _llamar(self, nombre, datos):
        self.llamadas.append((nombre, datos))
        if self.error:
            raise self.error


@pytest.fixture(autouse=True)
def sin_cliente_guardado(monkeypatch):
    monkeypatch.setattr(puertos, "_almacen", None)


def test_guardar_y_eliminar_usan_el_bucket_de_documentos(settings):
    settings.MINIO_BUCKET_DOCUMENTOS = "fotos-prueba"
    cliente = ClienteFalso()
    almacen = AlmacenS3(cliente=cliente)
    almacen.guardar(CLAVE, b"cifrado")
    assert almacen.obtener(CLAVE) == b"cifrado"
    almacen.eliminar(CLAVE)
    assert cliente.llamadas == [
        (
            "put_object",
            {"Bucket": "fotos-prueba", "Key": CLAVE, "Body": b"cifrado", "ContentType": "application/octet-stream"},
        ),
        ("get_object", {"Bucket": "fotos-prueba", "Key": CLAVE}),
        ("delete_object", {"Bucket": "fotos-prueba", "Key": CLAVE}),
    ]


@pytest.mark.parametrize("error", ERRORES, ids=lambda error: type(error).__name__)
@pytest.mark.parametrize("operacion", ["guardar", "obtener", "eliminar"])
def test_un_fallo_de_minio_falla_cerrado_sin_la_clave_en_el_log(caplog, operacion, error):
    almacen = AlmacenS3(cliente=ClienteFalso(error))
    with caplog.at_level(logging.DEBUG), pytest.raises(ServicioNoDisponible) as fallo:
        if operacion == "guardar":
            almacen.guardar(CLAVE, b"cifrado")
        elif operacion == "obtener":
            almacen.obtener(CLAVE)
        else:
            almacen.eliminar(CLAVE)
    [registro] = [r for r in caplog.records if r.name == "cuidadores.puertos"]
    assert type(error).__name__ in registro.getMessage() and registro.exc_info is None
    assert CLAVE not in caplog.text and CLAVE not in str(fallo.value)


@pytest.mark.django_db
@pytest.mark.parametrize(("ruta", "datos"), [("fijos/", alta_fijo), ("temporales/", alta_temporal)])
def test_si_minio_falla_registrar_responde_503(vinculados, monkeypatch, ruta, datos):
    monkeypatch.setattr(puertos, "almacen", lambda: AlmacenS3(cliente=ClienteFalso(ERRORES[0])))
    respuesta = padre().post(f"{URL}{ruta}", datos(), format="multipart")
    assert respuesta.status_code == 503, respuesta.json()
    assert CLAVE not in respuesta.content.decode()


def test_sin_url_no_hay_almacen(settings):
    settings.MINIO_ENDPOINT_URL = ""
    assert isinstance(puertos.almacen(), AlmacenSinConfigurar)
    for operacion in (lambda a: a.guardar(CLAVE, b""), lambda a: a.obtener(CLAVE), lambda a: a.eliminar(CLAVE)):
        with pytest.raises(ServicioNoDisponible):
            operacion(puertos.almacen())


def test_con_url_hay_un_solo_cliente_por_proceso(settings, monkeypatch):
    settings.MINIO_ENDPOINT_URL = "http://minio:9000"
    creados = []
    monkeypatch.setattr(puertos, "_cliente_s3", lambda: creados.append(1) or ClienteFalso())
    primero = puertos.almacen()
    assert isinstance(primero, AlmacenS3)
    assert puertos.almacen() is primero and creados == [1]


def test_el_cliente_real_usa_las_variables_minio(settings):
    settings.MINIO_ENDPOINT_URL = "http://minio:9000"
    settings.MINIO_REGION = "us-east-1"
    settings.MINIO_ACCESS_KEY, settings.MINIO_SECRET_KEY = "usuario", "secreto-de-prueba"
    cliente = puertos._cliente_s3()
    assert cliente.meta.endpoint_url == "http://minio:9000"
    assert cliente.meta.region_name == "us-east-1"
    assert (cliente.meta.config.connect_timeout, cliente.meta.config.read_timeout) == (2, 5)
