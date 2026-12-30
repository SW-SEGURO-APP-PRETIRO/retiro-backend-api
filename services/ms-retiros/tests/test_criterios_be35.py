"""Criterios de aceptación de BE-3.5 (#35): la entrega, la evidencia cifrada y la purga."""
import uuid
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from PIL import Image
from retiros import registro
from retiros.almacen import AlmacenEnMemoria, AlmacenSinConfigurar, usar
from retiros.models import EvidenciaHuerfana, PaseQR, Retiro, SesionSalida
from retiros.puertos import Instituciones, Retencion, ServicioNoDisponible
from retiros.purga import purgar
from shared.fotos_documento import MAX_FOTO_BYTES, descifrar_foto_documento
from tests.conftest import (
    DEL_PADRE,
    DEL_PADRE_HERMANO,
    ESTUDIANTE,
    FOTO_PNG,
    GUARDIA,
    HERMANO,
    OTRA_PUERTA,
    OTRO_PLANTEL,
    PADRE,
    PLANTEL,
    PUERTA,
    abrir,
    cliente,
    estatico,
    guardia,
    local,
    validar,
)

pytestmark = pytest.mark.django_db

LISTA = "/api/v1/retiros/"


@pytest.fixture(autouse=True)
def memoria():
    caja = AlmacenEnMemoria()
    usar(caja)
    yield caja
    usar(None)


def _png(lado=200, color="red"):
    buf = BytesIO()
    Image.new("RGB", (lado, lado), color).save(buf, format="PNG")
    return buf.getvalue()


def _jpeg():
    buf = BytesIO()
    Image.new("RGB", (200, 200), "blue").save(buf, format="JPEG")
    return buf.getvalue()


def _ficha_hermano(red):
    red.estudiantes_extra[HERMANO] = {
        "id": HERMANO,
        "institucion_id": PLANTEL,
        "nombres": "Lua",
        "apellidos": "Paz",
        "numero_documento": "1799999999",
        "estado": "ACTIVO",
        "curso_id": 3,
        "hora_salida_especial": None,
        "foto_documento": {"contenido": FOTO_PNG, "tipo": "image/png"},
    }


def _consumido(reloj, *autorizaciones):
    reloj(local("12:50"))
    token = abrir(None, *autorizaciones).json()["token"]
    assert validar(token).status_code == 200
    return token


def confirmar(token, estudiantes=(ESTUDIANTE,), imagen=None, quien=None, puerta=PUERTA, nombre="entrega.png"):
    if imagen is None:
        imagen = _png()
        nombre = "entrega.png"
    archivo = SimpleUploadedFile(nombre, imagen, content_type="image/png")
    return (quien or guardia()).post(
        LISTA,
        {"token": token, "puerta_id": str(puerta), "estudiante_ids": [str(n) for n in estudiantes], "foto": archivo},
        format="multipart",
    )


def _pase_usado():
    sesion = SesionSalida.objects.create(
        institucion_id=PLANTEL, cuidador_id=50, expira_en=local("18:00"), estado="ANULADA"
    )
    return PaseQR.objects.create(
        institucion_id=PLANTEL,
        cuidador_id=50,
        tipo="DINAMICO",
        sesion=sesion,
        hash_token=uuid.uuid4().hex + uuid.uuid4().hex,
        expira_en=local("18:00"),
        estado="USADO",
        usado_en=local("12:50"),
        emisor_id=500,
        acceso_emitido_en=local("07:00"),
    )


def _retiro(estudiante_id, cuando, clave, institucion_id=PLANTEL):
    pase = _pase_usado()
    return Retiro.objects.create(
        institucion_id=institucion_id,
        pase=pase,
        guardia_perfil_id=GUARDIA,
        puerta_id=PUERTA,
        estudiante_id=estudiante_id,
        foto_entrega_key=clave,
        fecha_hora=cuando,
        fecha_local=cuando.astimezone(ZoneInfo("America/Guayaquil")).date(),
    )


class _Plazo:
    def __init__(self, dias=90, caida=False, falta=False):
        self.dias, self.caida, self.falta = dias, caida, falta

    def retencion(self, institucion_id):
        if self.caida:
            raise ServicioNoDisponible("ms-instituciones no responde.")
        if self.falta:
            return None
        return Retencion(dias=self.dias, zona=ZoneInfo("America/Guayaquil"))


# --- Confirmar la entrega ---


def test_guarda_png_cifrado_y_no_devuelve_la_foto(reloj, memoria):
    token = _consumido(reloj)
    claro = _png()
    respuesta = confirmar(token, imagen=claro)
    assert respuesta.status_code == 201, respuesta.content
    assert respuesta["Cache-Control"] == "no-store"
    cuerpo = respuesta.json()
    assert "foto" not in respuesta.content.decode()
    fila = cuerpo["retiros"][0]
    assert fila["estudiante_id"] == ESTUDIANTE and fila["tiene_evidencia"] is True
    assert "foto_entrega_key" not in fila
    guardada = Retiro.objects.get()
    assert guardada.foto_entrega_key.startswith(f"evidencias/{PLANTEL}/")
    assert guardada.foto_entrega_key.endswith(".fernet")
    assert str(ESTUDIANTE) not in guardada.foto_entrega_key.split("/")
    assert guardada.fecha_local.isoformat() == "2027-01-11"
    assert guardada.guardia_perfil_id == GUARDIA and guardada.puerta_id == PUERTA
    descifrado, mime = descifrar_foto_documento(memoria.objetos[guardada.foto_entrega_key])
    assert mime == "image/png" and descifrado.startswith(b"\x89PNG")


def test_el_objeto_se_descifra_con_la_llave_del_servicio(reloj, memoria, settings):
    token = _consumido(reloj)
    confirmar(token, imagen=_jpeg(), nombre="entrega.jpg")
    cifra = next(iter(memoria.objetos.values()))
    claro, mime = descifrar_foto_documento(cifra, fernet_key=settings.FERNET_KEY)
    assert mime == "image/jpeg" and claro.startswith(b"\xff\xd8\xff")


def test_repetir_el_mismo_conjunto_no_sube_otra_foto(reloj, memoria):
    token = _consumido(reloj)
    assert confirmar(token, imagen=_png(color="red")).status_code == 201
    primera = dict(memoria.objetos)
    otra = confirmar(token, imagen=_jpeg(), nombre="otra.jpg")
    assert otra.status_code == 200
    assert memoria.objetos == primera
    assert Retiro.objects.count() == 1


def test_el_estatico_deja_una_entrega_por_dia(reloj, memoria):
    reloj(local("07:00"))
    alta = estatico()
    assert alta.status_code == 201, alta.content
    token = alta.json()["token"]
    reloj(local("12:50"))
    assert validar(token).status_code == 200
    assert confirmar(token).status_code == 201
    reloj(local("12:50", "2027-01-12"))
    assert validar(token).status_code == 200
    segunda = confirmar(token)
    assert segunda.status_code == 201, segunda.content
    assert Retiro.objects.count() == 2
    assert {fila.fecha_local.isoformat() for fila in Retiro.objects.all()} == {"2027-01-11", "2027-01-12"}
    assert len(memoria.objetos) == 2
    assert confirmar(token, imagen=_jpeg(), nombre="otra.jpg").status_code == 200
    assert len(memoria.objetos) == 2
    otro = _consumido_sin_reloj()
    assert confirmar(otro).status_code == 409
    assert Retiro.objects.count() == 2


def _consumido_sin_reloj():
    token = abrir().json()["token"]
    assert validar(token).status_code == 200
    return token


def test_otro_conjunto_del_mismo_pase_es_conflicto(reloj, red, memoria):
    _ficha_hermano(red)
    token = _consumido(reloj, DEL_PADRE, DEL_PADRE_HERMANO)
    assert confirmar(token, (ESTUDIANTE,)).status_code == 201
    assert confirmar(token, (ESTUDIANTE, HERMANO)).status_code == 409
    assert Retiro.objects.count() == 1 and len(memoria.objetos) == 1


def test_un_estudiante_que_no_esta_en_el_pase_no_se_registra(reloj, memoria):
    token = _consumido(reloj)
    assert confirmar(token, (HERMANO,)).status_code == 400
    assert not Retiro.objects.exists() and not memoria.objetos


def test_confirmar_antes_de_validar_no_escribe(reloj, memoria):
    reloj(local("12:50"))
    token = abrir().json()["token"]
    assert confirmar(token).status_code == 409
    assert not Retiro.objects.exists() and not memoria.objetos


def test_la_entrega_parcial_deja_al_hermano_para_otro_pase(reloj, red, memoria):
    _ficha_hermano(red)
    token = _consumido(reloj, DEL_PADRE, DEL_PADRE_HERMANO)
    assert confirmar(token, (ESTUDIANTE,)).status_code == 201
    assert not Retiro.objects.filter(estudiante_id=HERMANO).exists()
    otro = _consumido(reloj, DEL_PADRE_HERMANO)
    assert confirmar(otro, (HERMANO,)).status_code == 201
    repetido = _consumido(reloj, DEL_PADRE)
    assert confirmar(repetido, (ESTUDIANTE,)).status_code == 409
    assert set(Retiro.objects.values_list("estudiante_id", flat=True)) == {ESTUDIANTE, HERMANO}
    assert len(memoria.objetos) == 2


def test_la_misma_foto_cifrada_queda_en_un_objeto_por_estudiante(reloj, red, memoria):
    _ficha_hermano(red)
    token = _consumido(reloj, DEL_PADRE, DEL_PADRE_HERMANO)
    assert confirmar(token, (ESTUDIANTE, HERMANO)).status_code == 201
    assert len(memoria.objetos) == 2
    assert len(set(memoria.objetos.values())) == 1
    claves = set(Retiro.objects.values_list("foto_entrega_key", flat=True))
    assert claves == set(memoria.objetos) and len(claves) == 2


def test_si_la_autorizacion_cae_entre_validar_y_confirmar_no_hay_fila(reloj, red, memoria):
    token = _consumido(reloj)
    red.autorizaciones[DEL_PADRE].update(puede_retirar=False, motivo="NO_VIGENTE")
    respuesta = confirmar(token)
    assert respuesta.status_code == 403
    assert not Retiro.objects.exists() and not memoria.objetos


def test_fuera_de_jornada_o_en_otra_puerta_no_registra(reloj, memoria):
    token = _consumido(reloj)
    reloj(local("19:00"))
    assert confirmar(token).status_code == 403
    reloj(local("12:50"))
    assert confirmar(token, puerta=OTRA_PUERTA).status_code == 403
    assert not Retiro.objects.exists() and not memoria.objetos


def test_otros_roles_no_confirman(reloj):
    token = _consumido(reloj)
    for rol, perfil, plantel in (
        ("PADRE", PADRE, PLANTEL),
        ("ADMIN_ESCOLAR", 40, PLANTEL),
        ("ADMIN_SISTEMA", 41, None),
    ):
        assert confirmar(token, quien=cliente(rol, perfil, institucion_id=plantel)).status_code == 403
    assert not Retiro.objects.exists()


def test_un_codigo_invalido_no_cuenta_como_alerta(reloj, bus, memoria):
    reloj(local("12:50"))
    assert confirmar("a" * 43).status_code == 404
    assert bus.alertas == [] and not memoria.objetos


@pytest.mark.parametrize(
    "imagen",
    [b"", b"esto-no-es-una-imagen", _png(1), b"\x00" * (MAX_FOTO_BYTES + 1)],
)
def test_una_foto_invalida_no_deja_fila(reloj, memoria, imagen):
    token = _consumido(reloj)
    assert confirmar(token, imagen=imagen).status_code == 400
    assert not Retiro.objects.exists() and not memoria.objetos


def test_si_minio_no_esta_no_queda_fila(reloj):
    usar(AlmacenSinConfigurar())
    token = _consumido(reloj)
    assert confirmar(token).status_code == 503
    assert not Retiro.objects.exists()


def test_si_la_base_falla_despues_de_subir_se_borra_el_objeto(reloj, memoria, monkeypatch):
    token = _consumido(reloj)

    def estalla(*_args, **_kwargs):
        raise RuntimeError("la base no escribió")

    monkeypatch.setattr(Retiro.objects, "bulk_create", estalla)
    with pytest.raises(RuntimeError):
        confirmar(token)
    assert not memoria.objetos and not Retiro.objects.exists()
    assert not EvidenciaHuerfana.objects.exists()


def test_una_carrera_por_el_mismo_conjunto_devuelve_lo_guardado(reloj, memoria, monkeypatch):
    token = _consumido(reloj)
    visitas = {"n": 0}
    original = registro._los_de

    def los(pase_id, dia, bloquear=False):
        visitas["n"] += 1
        if visitas["n"] < 3:
            return original(pase_id, dia, bloquear=bloquear)
        return [
            SimpleNamespace(
                id=9,
                estudiante_id=ESTUDIANTE,
                fecha_hora=local("12:50"),
                foto_entrega_key="evidencias/1/ajena.fernet",
            )
        ]

    monkeypatch.setattr(registro, "_los_de", los)
    monkeypatch.setattr(Retiro.objects, "bulk_create", lambda *_a, **_k: (_ for _ in ()).throw(IntegrityError()))
    respuesta = confirmar(token)
    assert respuesta.status_code == 200
    assert respuesta.json()["retiros"][0]["estudiante_id"] == ESTUDIANTE
    assert not memoria.objetos


# --- Quién puede ver la evidencia ---


def _entregado(reloj):
    token = _consumido(reloj)
    assert confirmar(token).status_code == 201
    return Retiro.objects.get()


def test_el_padre_vinculado_y_el_admin_escolar_leen_la_foto(reloj, memoria):
    fila = _entregado(reloj)
    for quien in (cliente("PADRE", PADRE), cliente("ADMIN_ESCOLAR", 40)):
        foto = quien.get(f"{LISTA}{fila.pk}/evidencia/")
        assert foto.status_code == 200, foto.content
        assert foto["Cache-Control"] == "no-store"
        assert foto["X-Content-Type-Options"] == "nosniff"
        assert "Content-Disposition" not in foto
        assert foto["Content-Type"] == "image/png"
        assert foto.content.startswith(b"\x89PNG")
        lista = quien.get(LISTA)
        assert lista.status_code == 200 and lista["Cache-Control"] == "no-store"
        assert lista.json()["results"][0]["id"] == fila.pk
        assert "foto_entrega_key" not in lista.content.decode()


def test_el_admin_escolar_no_pregunta_el_vinculo(reloj, red):
    _entregado(reloj)
    antes = len(red.peticiones)
    assert cliente("ADMIN_ESCOLAR", 40).get(LISTA).status_code == 200
    nuevas = red.peticiones[antes:]
    assert not any(p.servicio == "ms-estudiantes" for p in nuevas)


def test_sin_vinculo_no_ve_la_lista_ni_la_foto(reloj, red):
    fila = _entregado(reloj)
    red.sin_vinculo.add(ESTUDIANTE)
    assert cliente().get(LISTA).json()["results"] == []
    foto = cliente().get(f"{LISTA}{fila.pk}/evidencia/")
    assert foto.status_code == 403


def test_guardia_y_admin_de_sistema_no_leen(reloj):
    fila = _entregado(reloj)
    for quien in (guardia(), cliente("ADMIN_SISTEMA", 41, institucion_id=None)):
        assert quien.get(LISTA).status_code == 403
        assert quien.get(f"{LISTA}{fila.pk}/evidencia/").status_code == 403


def test_otro_plantel_no_encuentra_el_retiro(reloj):
    fila = _entregado(reloj)
    quien = cliente("ADMIN_ESCOLAR", 40, institucion_id=OTRO_PLANTEL)
    assert quien.get(f"{LISTA}{fila.pk}/evidencia/").status_code == 404
    assert quien.get(LISTA).json()["results"] == []


def test_si_el_objeto_ya_no_esta_la_lectura_responde_404(reloj, memoria):
    fila = _entregado(reloj)
    memoria.objetos.clear()
    foto = cliente().get(f"{LISTA}{fila.pk}/evidencia/")
    assert foto.status_code == 404
    assert foto.json()["detalle"] == "La evidencia ya no está disponible."


def test_la_evidencia_purgada_responde_que_ya_no_esta(reloj):
    fila = _entregado(reloj)
    fila.foto_entrega_key = ""
    fila.save(update_fields=["foto_entrega_key"])
    foto = cliente().get(f"{LISTA}{fila.pk}/evidencia/")
    assert foto.status_code == 404
    assert foto.json()["detalle"] == "La evidencia ya no está disponible."


def test_si_estudiantes_no_responde_no_se_entrega_la_foto(reloj, red):
    fila = _entregado(reloj)
    red.caidos.add("ms-estudiantes")
    assert cliente().get(f"{LISTA}{fila.pk}/evidencia/").status_code == 503
    assert cliente().get(LISTA).status_code == 503


# --- Purga según el plazo vigente ---


def test_borra_lo_que_cumplio_el_plazo_y_conserva_lo_reciente(memoria):
    ahora = local("12:00")
    vieja = _retiro(ESTUDIANTE, ahora - timedelta(days=40), "evidencias/1/vieja.fernet")
    nueva = _retiro(HERMANO, ahora - timedelta(days=10), "evidencias/1/nueva.fernet")
    memoria.objetos[vieja.foto_entrega_key] = b"vieja"
    memoria.objetos[nueva.foto_entrega_key] = b"nueva"
    assert purgar(almacen=memoria, instituciones=_Plazo(90), ahora=ahora).borradas == 0
    assert purgar(almacen=memoria, instituciones=_Plazo(30), ahora=ahora).borradas == 1
    vieja.refresh_from_db()
    nueva.refresh_from_db()
    assert vieja.foto_entrega_key == "" and vieja.pk
    assert nueva.foto_entrega_key == "evidencias/1/nueva.fernet"
    assert "evidencias/1/vieja.fernet" not in memoria.objetos
    assert Retiro.objects.count() == 2


def test_si_instituciones_no_responde_no_borra(memoria):
    ahora = local("12:00")
    fila = _retiro(ESTUDIANTE, ahora - timedelta(days=400), "evidencias/1/queda.fernet")
    memoria.objetos[fila.foto_entrega_key] = b"x"
    resultado = purgar(almacen=memoria, instituciones=_Plazo(caida=True), ahora=ahora)
    assert resultado.borradas == 0 and resultado.fallos == 1
    fila.refresh_from_db()
    assert fila.foto_entrega_key == "evidencias/1/queda.fernet"


def test_un_plazo_fuera_de_rango_o_un_plantel_desconocido_no_borra(red, memoria):
    ahora = local("12:00")
    fila = _retiro(ESTUDIANTE, ahora - timedelta(days=400), "evidencias/1/queda.fernet")
    memoria.objetos[fila.foto_entrega_key] = b"x"
    red.retencion_dias = 10
    cliente_http = Instituciones("http://ms-instituciones:8000", "")
    resultado = purgar(almacen=memoria, instituciones=cliente_http, ahora=ahora)
    assert resultado.borradas == 0 and resultado.fallos == 1
    fila.institucion_id = OTRO_PLANTEL
    fila.save(update_fields=["institucion_id"])
    red.retencion_dias = 30
    resultado = purgar(almacen=memoria, instituciones=cliente_http, ahora=ahora)
    assert resultado.borradas == 0 and resultado.fallos == 1
    assert memoria.objetos[fila.foto_entrega_key] == b"x"


def test_un_objeto_que_ya_no_esta_permite_olvidar_la_clave(memoria):
    ahora = local("12:00")
    fila = _retiro(ESTUDIANTE, ahora - timedelta(days=40), "evidencias/1/ausente.fernet")
    assert purgar(almacen=memoria, instituciones=_Plazo(30), ahora=ahora).borradas == 1
    fila.refresh_from_db()
    assert fila.foto_entrega_key == ""


def test_sin_bucket_la_purga_no_olvida_la_clave():
    ahora = local("12:00")
    fila = _retiro(ESTUDIANTE, ahora - timedelta(days=40), "evidencias/1/sigue.fernet")
    resultado = purgar(almacen=AlmacenSinConfigurar(), instituciones=_Plazo(30), ahora=ahora)
    assert resultado.borradas == 0 and resultado.fallos == 1
    fila.refresh_from_db()
    assert fila.foto_entrega_key == "evidencias/1/sigue.fernet"


def test_una_subida_sin_fila_la_borra_la_purga(reloj, memoria, monkeypatch):
    token = _consumido(reloj)

    def estalla(*_args, **_kwargs):
        raise RuntimeError("la base no escribió")

    def no_borra(_clave):
        raise ServicioNoDisponible("no se pudo borrar")

    monkeypatch.setattr(Retiro.objects, "bulk_create", estalla)
    memoria.eliminar = no_borra
    with pytest.raises(RuntimeError):
        confirmar(token)
    assert memoria.objetos and EvidenciaHuerfana.objects.count() == 1
    memoria.eliminar = AlmacenEnMemoria.eliminar.__get__(memoria, AlmacenEnMemoria)
    # Menos de una hora: puede ser la confirmación en curso. No se borra.
    EvidenciaHuerfana.objects.update(creada_en=local("12:50"))
    assert purgar(almacen=memoria, instituciones=_Plazo(caida=True), ahora=local("12:50")).borradas == 0
    assert memoria.objetos and EvidenciaHuerfana.objects.count() == 1
    EvidenciaHuerfana.objects.update(creada_en=local("10:00"))
    resultado = purgar(almacen=memoria, instituciones=_Plazo(caida=True), ahora=local("12:50"))
    assert resultado.borradas == 1 and resultado.fallos == 0
    assert not EvidenciaHuerfana.objects.exists() and not memoria.objetos


def test_el_comando_falla_si_no_pudo_purgar_todo(monkeypatch):
    monkeypatch.setattr(
        "retiros.management.commands.purgar_evidencias.purgar",
        lambda **_kwargs: SimpleNamespace(borradas=0, fallos=1),
    )
    with pytest.raises(CommandError):
        call_command("purgar_evidencias")
