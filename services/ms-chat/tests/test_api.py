"""REST del chat: salas, aislamiento por plantel, roles, sanitización y presencia."""
import pytest
from django.db import IntegrityError, transaction

from chat import presencia, salas
from chat.identidades import ServicioNoDisponible
from chat.models import LecturaMensajeChat, MensajeChat, SalaChat, SalaParticipante
from tests.conftest import access, access_admin_sistema, cliente

pytestmark = pytest.mark.django_db
B = "/api/v1/chat"


def uno(**extra):
    return cliente(access(1, **extra))


def privada(con=2):
    respuesta = uno().post(f"{B}/salas/", {"destinatario_id": con}, format="json")
    assert respuesta.status_code in (200, 201), respuesta.data
    return respuesta.data["id"]


def enviar(api, sala_id, contenido="Hola"):
    return api.post(f"{B}/salas/{sala_id}/mensajes/", {"contenido": contenido}, format="json")


RUTAS = [
    ("get", "salas/"),
    ("post", "salas/"),
    ("get", "salas/general/"),
    ("post", "salas/general/"),
    ("get", "salas/1/mensajes/"),
    ("post", "salas/1/mensajes/"),
    ("post", "mensajes/1/leido/"),
    ("get", "contactos/"),
    ("get", "conectados/"),
]


@pytest.mark.parametrize("metodo, ruta", RUTAS)
def test_admin_sistema_recibe_403_y_sin_token_401(metodo, ruta):
    datos = {"destinatario_id": 2, "contenido": "x", "institucion_id": 4}
    admin = getattr(cliente(access_admin_sistema()), metodo)(f"{B}/{ruta}", datos, format="json")
    assert admin.status_code == 403 and set(admin.data) == {"detalle"}
    assert getattr(cliente(), metodo)(f"{B}/{ruta}", datos, format="json").status_code == 401
    assert not SalaChat.objects.exists()


@pytest.mark.parametrize("rol", ["ADMIN_ESCOLAR", "PADRE"])
def test_administrador_escolar_y_padre_entran(rol):
    assert uno(rol=rol).get(f"{B}/salas/").status_code == 200


@pytest.mark.parametrize("rol", ["GUARDIA", "CUIDADOR_FIJO"])
@pytest.mark.parametrize("metodo, ruta", RUTAS)
def test_guardia_y_cuidador_fijo_reciben_403(metodo, ruta, rol):
    datos = {"destinatario_id": 2, "contenido": "x"}
    assert getattr(uno(rol=rol), metodo)(f"{B}/{ruta}", datos, format="json").status_code == 403
    assert not SalaChat.objects.exists()


def test_access_revocado_401_y_redis_caido_503(redis_falso):
    api = cliente(access(1, jti="revocado"))
    redis_falso.claves.add("jti_revocado:revocado")
    assert api.get(f"{B}/salas/").status_code == 401
    redis_falso.caido = True
    assert api.get(f"{B}/salas/").status_code == 503


def test_la_general_es_una_por_plantel():
    assert uno().post(f"{B}/salas/general/", {"contenido": "Aviso"}, format="json").status_code == 201
    vecino = cliente(access(2)).get(f"{B}/salas/general/").data
    assert [m["contenido"] for m in vecino["mensajes"]] == ["Aviso"]
    # El plantel sale del token: pedir otro no sirve.
    ajeno = cliente(access(9, 7)).get(f"{B}/salas/general/", {"institucion_id": 4}).data
    assert ajeno["mensajes"] == [] and ajeno["sala"]["id"] != vecino["sala"]["id"]


def test_una_sala_de_otro_plantel_no_se_distingue_de_una_inexistente():
    general = uno().get(f"{B}/salas/general/").data["sala"]["id"]
    ajeno = cliente(access(9, 7))
    leer, inexistente = ajeno.get(f"{B}/salas/{general}/mensajes/"), ajeno.get(f"{B}/salas/99999/mensajes/")
    assert (leer.status_code, leer.data) == (404, inexistente.data)
    assert enviar(ajeno, general).status_code == 404
    assert not MensajeChat.objects.exists()


def test_la_privada_es_la_misma_para_las_dos_personas():
    primera = uno().post(f"{B}/salas/", {"destinatario_id": 2}, format="json")
    segunda = cliente(access(2)).post(f"{B}/salas/", {"destinatario_id": 1}, format="json")
    assert (primera.status_code, segunda.status_code) == (201, 200)
    assert primera.data["id"] == segunda.data["id"] and primera.data["participantes"] == [1, 2]


def test_la_base_impide_salas_duplicadas():
    for tipo, pareja in (("GENERAL", ""), ("PRIVADA", "1-2")):
        SalaChat.objects.create(institucion_id=4, tipo=tipo, pareja=pareja)
        with pytest.raises(IntegrityError), transaction.atomic():
            SalaChat.objects.create(institucion_id=4, tipo=tipo, pareja=pareja)


@pytest.mark.parametrize("destinatario, estado", [(1, 400), (9, 404), (12345, 404), (0, 400), ("x", 400)])
def test_destinatario_no_valido(destinatario, estado):
    respuesta = uno().post(f"{B}/salas/", {"destinatario_id": destinatario}, format="json")
    assert respuesta.status_code == estado
    assert not SalaChat.objects.exists()


def test_sin_ms_identidades_no_se_abre_la_privada(monkeypatch):
    def caido(*_):
        raise ServicioNoDisponible("caído")

    monkeypatch.setattr(salas, "usa_el_chat_en", caido)
    assert uno().post(f"{B}/salas/", {"destinatario_id": 2}, format="json").status_code == 503
    assert not SalaChat.objects.exists()


def test_un_tercero_del_mismo_plantel_no_ve_la_privada():
    sala = privada()
    mensaje = enviar(uno(), sala).data["id"]
    tercero = cliente(access(3, rol="ADMIN_ESCOLAR"))
    assert tercero.get(f"{B}/salas/{sala}/mensajes/").status_code == 404
    assert enviar(tercero, sala).status_code == 404
    assert tercero.post(f"{B}/mensajes/{mensaje}/leido/").status_code == 404
    assert sala not in [s["id"] for s in tercero.get(f"{B}/salas/").data]


def test_quien_cambia_de_plantel_pierde_sus_salas():
    sala = privada()
    mudado = cliente(access(2, 7))
    assert mudado.get(f"{B}/salas/{sala}/mensajes/").status_code == 404
    assert mudado.get(f"{B}/contactos/").data == {"contactos": []}


def test_contactos_solo_de_privadas():
    privada()
    cliente(access(3)).post(f"{B}/salas/general/", {"contenido": "x"}, format="json")
    uno().post(f"{B}/salas/general/", {"contenido": "x"}, format="json")
    assert uno().get(f"{B}/contactos/").data == {"contactos": [2]}


@pytest.mark.parametrize(
    "enviado, guardado",
    [
        ("<script>alert(1)</script>Hola", "alert(1)Hola"),
        ("<img src=x onerror=alert(1)>Hola", "Hola"),
        ("<scr<script>ipt>Hola", "ipt>Hola"),
        ("Sale a las 2 < 3", "Sale a las 2 < 3"),
    ],
)
def test_el_mensaje_se_guarda_sin_etiquetas(enviado, guardado):
    respuesta = enviar(uno(), privada(), enviado)
    assert respuesta.status_code == 201
    assert respuesta.data["contenido"] == MensajeChat.objects.get().contenido == guardado


@pytest.mark.parametrize("contenido", ["", "   ", "<b></b>", "x" * 2001, None])
def test_mensaje_no_valido(contenido):
    assert enviar(uno(), privada(), contenido).status_code == 400
    assert not MensajeChat.objects.exists()


def test_el_nombre_de_la_sala_tambien_se_sanitiza():
    sala = uno().post(f"{B}/salas/", {"destinatario_id": 2, "nombre": "<b>Ana</b>"}, format="json")
    assert sala.data["nombre"] == "Ana"


def test_el_historial_trae_lo_mas_reciente_y_se_pagina():
    sala = privada()
    MensajeChat.objects.bulk_create(
        MensajeChat(institucion_id=4, sala_id=sala, autor_id=1, contenido=str(n)) for n in range(60)
    )
    reciente = uno().get(f"{B}/salas/{sala}/mensajes/").data
    assert [m["contenido"] for m in reciente["mensajes"]] == [str(n) for n in range(10, 60)]
    assert reciente["hay_mas"] is True
    anterior = uno().get(f"{B}/salas/{sala}/mensajes/", {"antes_de": reciente["mensajes"][0]["id"]}).data
    assert [m["contenido"] for m in anterior["mensajes"]] == [str(n) for n in range(10)]
    assert anterior["hay_mas"] is False
    assert uno().get(f"{B}/salas/{sala}/mensajes/", {"antes_de": "x"}).status_code == 400


def test_la_lista_trae_privadas_y_ultimo_mensaje():
    sala = privada()
    enviar(uno(), sala, "primero")
    enviar(uno(), sala, "segundo")
    general, conversacion = cliente(access(2)).get(f"{B}/salas/").data
    assert (general["tipo"], general["ultimo_mensaje"]) == ("GENERAL", None)
    assert (conversacion["id"], conversacion["ultimo_mensaje"]["contenido"]) == (sala, "segundo")


def test_leer_es_idempotente_y_el_autor_no_figura():
    mensaje = enviar(uno(), privada()).data["id"]
    dos = cliente(access(2))
    for _ in range(2):
        assert dos.post(f"{B}/mensajes/{mensaje}/leido/").data["leido_por"] == [2]
    assert uno().post(f"{B}/mensajes/{mensaje}/leido/").data["leido_por"] == [2]
    assert LecturaMensajeChat.objects.count() == 1


def test_conectados_solo_del_propio_plantel_y_sin_vencidos(redis_falso):
    lejos = 9_999_999_999
    redis_falso.ordenados = {
        presencia._clave(4): {"1:a": lejos, "1:b": lejos, "2:c": lejos, "3:d": 1},
        presencia._clave(7): {"9:e": lejos},
    }
    assert uno().get(f"{B}/conectados/").data == {"disponible": True, "usuarios": [1, 2]}


def test_quien_escribe_en_la_general_queda_como_participante_una_vez():
    for _ in range(2):
        uno().post(f"{B}/salas/general/", {"contenido": "x"}, format="json")
    assert SalaParticipante.objects.filter(usuario_id=1).count() == 1


@pytest.mark.parametrize("ruta", ["/health", "/schema/", "/docs/", "/metrics"])
def test_rutas_internas_responden_sin_token(ruta):
    assert cliente().get(ruta).status_code == 200
