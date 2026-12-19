"""Pruebas de validador único de fotografías, strip EXIF y cifrado Fernet (#26, #30)."""
from datetime import date
from io import BytesIO
import logging

import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from estudiantes.fotos import (
    MAGIC_JPEG,
    MAGIC_PNG,
    MAX_FOTO_BYTES,
    FotoDocumentoInvalidaError,
    cifrar_foto_documento,
    descifrar_foto_documento,
    validar_y_sanitizar_imagen,
)
from estudiantes.models import Estudiante, RelacionPadreEstudiante
from estudiantes.storage import ObjectStorageError
from tests.conftest import emitir_jwt, generar_jpeg_con_exif_bytes, generar_png_bytes

pytestmark = pytest.mark.django_db


def _auth(client: APIClient, **jwt_kwargs) -> None:
    token, _ = emitir_jwt(**jwt_kwargs)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")


def test_validador_rechaza_vacio_sobrepeso_magia_falsa_y_dimensiones_invalidas():
    # Vacío
    with pytest.raises(FotoDocumentoInvalidaError, match="vacío"):
        validar_y_sanitizar_imagen(b"")

    # Más de 5.242.880 bytes
    excedido = MAGIC_PNG + (b"0" * (MAX_FOTO_BYTES + 1 - len(MAGIC_PNG)))
    with pytest.raises(FotoDocumentoInvalidaError, match="máximo"):
        validar_y_sanitizar_imagen(excedido)

    # Extensión .png pero contenido texto/GIF/PDF (cabecera mágica inválida)
    for falso in [b"no soy imagen", b"GIF89a\x01\x00\x01\x00", b"%PDF-1.4\n..."]:
        with pytest.raises(FotoDocumentoInvalidaError, match="cabecera mágica"):
            validar_y_sanitizar_imagen(falso)

    # Menor a 200 px por lado
    with pytest.raises(FotoDocumentoInvalidaError, match="200x200"):
        validar_y_sanitizar_imagen(generar_png_bytes(199, 300))
    with pytest.raises(FotoDocumentoInvalidaError, match="200x200"):
        validar_y_sanitizar_imagen(generar_png_bytes(300, 199))

    # Mayor a 20 megapíxeles (5000 x 4001 = 20.005.000 px)
    buf_20mp = BytesIO()
    Image.new("L", (5000, 4001), 128).save(buf_20mp, format="PNG")
    with pytest.raises(FotoDocumentoInvalidaError, match="20 megapíxeles"):
        validar_y_sanitizar_imagen(buf_20mp.getvalue())


def test_validador_modo_solo_png_para_cuidador_y_recodificacion_sin_exif():
    png_bytes = generar_png_bytes(250, 250)
    jpeg_con_exif = generar_jpeg_con_exif_bytes(250, 250)
    assert len(Image.open(BytesIO(jpeg_con_exif)).getexif()) > 0

    # Modo estudiante/padre (solo_png=False): acepta PNG y JPEG y elimina EXIF
    limpio_png, mime_png = validar_y_sanitizar_imagen(png_bytes, solo_png=False)
    assert mime_png == "image/png"
    assert limpio_png.startswith(MAGIC_PNG)

    limpio_jpeg, mime_jpeg = validar_y_sanitizar_imagen(jpeg_con_exif, solo_png=False)
    assert mime_jpeg == "image/jpeg"
    assert limpio_jpeg.startswith(MAGIC_JPEG)
    assert len(Image.open(BytesIO(limpio_jpeg)).getexif()) == 0
    assert b"CamaraSecreta" not in limpio_jpeg
    assert b"AutorSecreto" not in limpio_jpeg

    # Modo cuidador BE-2.4 (solo_png=True): acepta PNG y rechaza JPEG válido
    _, mime_solo_png = validar_y_sanitizar_imagen(png_bytes, solo_png=True)
    assert mime_solo_png == "image/png"
    with pytest.raises(FotoDocumentoInvalidaError, match="solo se permite imagen PNG"):
        validar_y_sanitizar_imagen(jpeg_con_exif, solo_png=True)

    # Cifrado / descifrado Fernet
    cifrado, _ = cifrar_foto_documento(jpeg_con_exif)
    assert not cifrado.startswith(MAGIC_JPEG)
    descifrado, mime_desc = descifrar_foto_documento(cifrado)
    assert mime_desc == "image/jpeg"
    assert len(Image.open(BytesIO(descifrado)).getexif()) == 0


def test_endpoints_foto_documento_cifrado_fernet_strip_exif_y_control_acceso(fake_storage):
    client = APIClient()
    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Sofía",
        apellidos="Vargas",
        fecha_nacimiento=date(2016, 8, 20),
        curso_id=1,
    )
    RelacionPadreEstudiante.objects.create(institucion_id=1, padre_perfil_id=700, estudiante=est, vigente=True)
    RelacionPadreEstudiante.objects.create(institucion_id=1, padre_perfil_id=701, estudiante=est, vigente=False)

    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    # Archivo vacío por HTTP -> 400
    resp_vacio = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("vacio.png", b"", content_type="image/png")},
        format="multipart",
    )
    assert resp_vacio.status_code == 400

    # Archivo renombrado .png con contenido falso -> 400
    resp_falso = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("doc.png", b"no es un png real", content_type="image/png")},
        format="multipart",
    )
    assert resp_falso.status_code == 400

    # Subida JPEG con EXIF -> 200, guardado cifrado con Fernet en MinIO
    jpeg_exif = generar_jpeg_con_exif_bytes(320, 240)
    resp_put = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("cedula.jpg", jpeg_exif, content_type="image/jpeg")},
        format="multipart",
    )
    assert resp_put.status_code == 200
    clave_1 = resp_put.json()["foto_key"]
    assert clave_1 in fake_storage.objetos

    blob_cifrado = fake_storage.objetos[clave_1]
    assert not blob_cifrado.startswith(MAGIC_JPEG)
    assert not blob_cifrado.startswith(MAGIC_PNG)
    plaintext = Fernet(settings.FERNET_KEY.encode("utf-8")).decrypt(blob_cifrado)
    assert plaintext.startswith(MAGIC_JPEG)
    assert b"CamaraSecreta" not in plaintext

    # Descarga por ADMIN_ESCOLAR y PADRE vinculado vigente -> 200 sin EXIF ni caché
    resp_admin = client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/")
    assert resp_admin.status_code == 200
    assert resp_admin["Content-Type"] == "image/jpeg"
    assert "no-store" in resp_admin["Cache-Control"]
    assert len(Image.open(BytesIO(resp_admin.content)).getexif()) == 0

    _auth(client, sub="70", rol="PADRE", institucion_id=1, perfil_id=700)
    assert client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 200

    # PADRE con vínculo revocado o ajeno -> 403; ADMIN_ESCOLAR de otro colegio -> 404; ADMIN_SISTEMA -> 403
    _auth(client, sub="71", rol="PADRE", institucion_id=1, perfil_id=701)
    assert client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 403

    _auth(client, sub="72", rol="PADRE", institucion_id=1, perfil_id=799)
    assert client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 403

    _auth(client, sub="20", rol="ADMIN_ESCOLAR", institucion_id=2)
    assert client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 404

    _auth(client, sub="1", rol="ADMIN_SISTEMA", institucion_id=None)
    assert client.get(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 403

    # Reemplazar foto por PNG borra el objeto anterior en storage
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=False)
    resp_put_2 = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("cedula.png", generar_png_bytes(300, 300), content_type="image/png")},
        format="multipart",
    )
    assert resp_put_2.status_code == 200
    clave_2 = resp_put_2.json()["foto_key"]
    assert clave_2 != clave_1
    assert clave_1 not in fake_storage.objetos
    assert clave_2 in fake_storage.objetos

    # Borrado manual exige step_up=True
    assert client.delete(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 403
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    assert client.delete(f"/api/v1/estudiantes/{est.pk}/foto-documento/").status_code == 204
    assert clave_2 not in fake_storage.objetos
    est.refresh_from_db()
    assert est.foto_key is None


def test_rechaza_foto_mayor_a_5mb_en_parser_y_sin_llamar_read(monkeypatch):
    client = APIClient()
    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Carlos",
        apellidos="Vera",
        fecha_nacimiento=date(2016, 8, 20),
        curso_id=1,
    )
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    # Subida HTTP multipart > 5 MB -> 413 desde el parser acotado
    cuerpo_excedido = MAGIC_PNG + (b"0" * (MAX_FOTO_BYTES + 1 - len(MAGIC_PNG)))
    resp_grande = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("grande.png", cuerpo_excedido, content_type="image/png")},
        format="multipart",
    )
    assert resp_grande.status_code == 413

    # Comprobación directa de que archivo.size > MAX_FOTO_BYTES y size == 0 se rechazan sin llamar .read()
    from django.http import QueryDict
    from django.utils.datastructures import MultiValueDict
    from rest_framework.parsers import DataAndFiles

    from estudiantes.uploads import LimitedMultiPartParser

    class ArchivoNoLeible:
        def __init__(self, size: int) -> None:
            self.size = size

        def read(self, *_args, **_kwargs):
            raise AssertionError("No debe leer el archivo cuando size es 0 o supera MAX_FOTO_BYTES.")

    archivo_actual = {"obj": ArchivoNoLeible(MAX_FOTO_BYTES + 1)}
    monkeypatch.setattr(
        LimitedMultiPartParser,
        "parse",
        lambda self, stream, media_type=None, parser_context=None: DataAndFiles(
            QueryDict(),
            MultiValueDict({"foto": [archivo_actual["obj"]]}),
        ),
    )

    resp_sin_leer_grande = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        data=b"ignorado",
        content_type="multipart/form-data; boundary=testboundary",
    )
    assert resp_sin_leer_grande.status_code == 413

    archivo_actual["obj"] = ArchivoNoLeible(0)
    resp_sin_leer_vacio = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        data=b"ignorado",
        content_type="multipart/form-data; boundary=testboundary",
    )
    assert resp_sin_leer_vacio.status_code == 400


def test_reemplazo_foto_reintenta_y_revierte_registrando_huerfana_si_borrado_falla(fake_storage, caplog):
    client = APIClient()
    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Elena",
        apellidos="Mora",
        fecha_nacimiento=date(2016, 4, 15),
        curso_id=1,
    )
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1)

    clave_1 = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("uno.png", generar_png_bytes(250, 250), content_type="image/png")},
        format="multipart",
    ).json()["foto_key"]

    original_eliminar = fake_storage.eliminar
    intentos = {"count": 0}

    def eliminar_con_fallo_transitorio(key: str) -> None:
        if key == clave_1:
            intentos["count"] += 1
            if intentos["count"] == 1:
                raise ObjectStorageError("Fallo transitorio de MinIO")
        original_eliminar(key)

    fake_storage.eliminar = eliminar_con_fallo_transitorio
    resp_reintento = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("dos.png", generar_png_bytes(260, 260), content_type="image/png")},
        format="multipart",
    )
    assert resp_reintento.status_code == 200
    clave_2 = resp_reintento.json()["foto_key"]
    assert clave_2 != clave_1
    assert clave_1 not in fake_storage.objetos
    assert clave_2 in fake_storage.objetos

    # Si ambos intentos de borrado de clave_2 fallan, registra error con la clave huérfana y revierte
    def eliminar_siempre_falla_clave_2(key: str) -> None:
        if key == clave_2:
            raise ObjectStorageError("MinIO no pudo eliminar")
        original_eliminar(key)

    fake_storage.eliminar = eliminar_siempre_falla_clave_2
    with caplog.at_level(logging.ERROR):
        resp_error = client.put(
            f"/api/v1/estudiantes/{est.pk}/foto-documento/",
            {"foto": SimpleUploadedFile("tres.png", generar_png_bytes(270, 270), content_type="image/png")},
            format="multipart",
        )

    assert resp_error.status_code == 503
    est.refresh_from_db()
    assert est.foto_key == clave_2
    assert list(fake_storage.objetos.keys()) == [clave_2]
    assert clave_2 in caplog.text


def test_fallo_minio_al_eliminar_o_inactivar_no_emite_evento_exito(fake_storage, eventos_publicados):
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Lucía",
        apellidos="Paredes",
        fecha_nacimiento=date(2016, 4, 15),
        curso_id=1,
    )
    clave = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("doc.png", generar_png_bytes(250, 250), content_type="image/png")},
        format="multipart",
    ).json()["foto_key"]
    eventos_publicados.clear()

    def _fallo_eliminar(_key: str) -> None:
        raise ObjectStorageError("MinIO indisponible")

    fake_storage.eliminar = _fallo_eliminar

    resp_del = client.delete(f"/api/v1/estudiantes/{est.pk}/foto-documento/")
    assert resp_del.status_code == 503
    est.refresh_from_db()
    assert est.foto_key == clave
    assert clave in fake_storage.objetos
    assert not any(ev["tipo"] == "estudiante.foto_eliminada" for _, ev in eventos_publicados)

    resp_inact = client.patch(f"/api/v1/estudiantes/{est.pk}/", {"estado": "INACTIVO"}, format="json")
    assert resp_inact.status_code == 503
    est.refresh_from_db()
    assert est.estado == Estudiante.Estado.ACTIVO
    assert est.foto_key == clave
    assert clave in fake_storage.objetos
    assert not any(ev["tipo"] == "estudiante.inactivado" for _, ev in eventos_publicados)


def test_fallo_rabbitmq_tras_borrar_foto_restaura_objeto_y_revierte_bd(fake_storage, monkeypatch):
    client = APIClient()
    _auth(client, sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    est = Estudiante.objects.create(
        institucion_id=1,
        cedula="1710034065",
        nombres="Mateo",
        apellidos="Ríos",
        fecha_nacimiento=date(2016, 4, 15),
        curso_id=1,
    )
    clave = client.put(
        f"/api/v1/estudiantes/{est.pk}/foto-documento/",
        {"foto": SimpleUploadedFile("doc.png", generar_png_bytes(250, 250), content_type="image/png")},
        format="multipart",
    ).json()["foto_key"]
    blob_original = fake_storage.objetos[clave]

    def _boom(*_args, **_kwargs):
        raise ConnectionError("RabbitMQ caído")

    monkeypatch.setattr("estudiantes.eventos.publicar", _boom)

    resp_del = client.delete(f"/api/v1/estudiantes/{est.pk}/foto-documento/")
    assert resp_del.status_code == 503
    est.refresh_from_db()
    assert est.foto_key == clave
    assert fake_storage.objetos.get(clave) == blob_original

    resp_inact = client.patch(f"/api/v1/estudiantes/{est.pk}/", {"estado": "INACTIVO"}, format="json")
    assert resp_inact.status_code == 503
    est.refresh_from_db()
    assert est.estado == Estudiante.Estado.ACTIVO
    assert est.foto_key == clave
    assert fake_storage.objetos.get(clave) == blob_original


def test_emitir_jwt_step_up_dura_300s_y_normal_900s():
    import jwt

    token_step_up, _ = emitir_jwt(sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=True)
    claims_step_up = jwt.decode(token_step_up, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    assert claims_step_up["exp"] - claims_step_up["iat"] == 300

    token_normal, _ = emitir_jwt(sub="10", rol="ADMIN_ESCOLAR", institucion_id=1, step_up=False)
    claims_normal = jwt.decode(token_normal, settings.JWT_PUBLIC_KEY, algorithms=["RS256"])
    assert claims_normal["exp"] - claims_normal["iat"] == 900
