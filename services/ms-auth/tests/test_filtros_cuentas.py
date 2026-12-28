"""`GET cuentas/` por rol e institución, y el cliente de las rutas de `ms-identidades` que usa (BE-1.10)."""
import json
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
from django.conf import settings

from cuentas import administracion, identidades, internos
from cuentas.errores import Conflicto, FiltroDemasiadoAmplio, ServicioNoDisponible
from cuentas.identidades import IdentidadesHttp, IdentidadesSinConfigurar, Membresia
from cuentas.models import Usuario
from tests.plantel import PlantelFalso
from tests.test_administracion import administrador, fallo, listar  # noqa: F401
from tests.test_sesiones import abrir  # noqa: F401


@pytest.fixture
def plantel(monkeypatch):
    falso = PlantelFalso()
    monkeypatch.setattr(identidades, "identidades", lambda: falso)
    return falso


def crear(cuantas, estado="ACTIVA", prefijo="p") -> list[int]:
    correos = [f"{prefijo}{n}@example.com" for n in range(cuantas)]
    Usuario.objects.bulk_create(Usuario(correo=c, password_hash="x", estado_cuenta=estado) for c in correos)
    return list(Usuario.objects.filter(correo__in=correos).order_by("pk").values_list("pk", flat=True))


def ids(respuesta) -> list[int]:
    assert respuesta.status_code == 200, respuesta.json()
    return [cuenta["usuario_id"] for cuenta in respuesta.json()["datos"]["cuentas"]]


# --- Listado ---


def test_filtra_por_rol_institucion_y_estado(plantel, administrador, listar):  # noqa: F811
    admin, normal, _ = administrador()
    padre, guardia, escolar, ajeno, antiguo = crear(5)
    (bloqueado,) = crear(1, "BLOQUEADA", "b")
    plantel.poner(padre, "PADRE")
    plantel.poner(bloqueado, "PADRE")
    plantel.poner(guardia, "GUARDIA")
    plantel.poner(escolar)
    plantel.poner(ajeno, "PADRE", institucion_id=8)
    plantel.poner(antiguo, "PADRE", activa=False)
    assert ids(listar(normal, rol="PADRE")) == [padre, ajeno, bloqueado]
    assert ids(listar(normal, institucion_id=7)) == [padre, guardia, escolar, bloqueado]
    assert ids(listar(normal, rol="PADRE", institucion_id=7)) == [padre, bloqueado]
    assert ids(listar(normal, rol="PADRE", institucion_id=7, estado="BLOQUEADA")) == [bloqueado]
    assert ids(listar(normal, institucion_id=99)) == []
    assert ids(listar(normal, rol="ADMIN_SISTEMA")) == [admin.pk]
    assert ids(listar(normal, rol="ADMIN_SISTEMA", institucion_id=7)) == []


def test_los_totales_y_las_paginas_cuentan_todos_los_filtros(plantel, administrador, listar, monkeypatch):  # noqa: F811
    _, normal, _ = administrador()
    # Lotes pequeños: 45 ids se consultan en 7 partes.
    monkeypatch.setattr(administracion, "LOTE_IDS", 7)
    activas, pendientes = crear(22), crear(23, "PENDIENTE", "q")
    # Al revés y mezcladas: el orden de `ms-identidades` no es el del listado.
    for usuario_id in reversed(activas + pendientes):
        plantel.poner(usuario_id, "PADRE")
    primera = listar(normal, rol="PADRE", estado="PENDIENTE")
    datos = primera.json()["datos"]
    assert (datos["total"], datos["pagina"], datos["paginas"]) == (23, 1, 2)
    assert ids(primera) == pendientes[:20]
    assert ids(listar(normal, rol="PADRE", estado="PENDIENTE", pagina=2)) == pendientes[20:]
    todas = [i for pagina in (1, 2, 3) for i in ids(listar(normal, rol="PADRE", pagina=pagina))]
    assert todas == activas + pendientes


def test_una_cuenta_que_no_esta_en_db_auth_no_infla_el_total(plantel, administrador, listar):  # noqa: F811
    admin, normal, _ = administrador()
    (padre,) = crear(1)
    plantel.poner(padre, "PADRE")
    plantel.poner(9999, "PADRE")
    # Una membresía no convierte a un ADMIN_SISTEMA en padre.
    plantel.poner(admin.pk, "PADRE")
    respuesta = listar(normal, rol="PADRE")
    assert ids(respuesta) == [padre] and respuesta.json()["datos"]["total"] == 1


@pytest.mark.parametrize("filtro", [{"rol": "PADRE"}, {"institucion_id": 7}])
def test_sin_ms_identidades_no_sale_una_lista_sin_filtrar(filtro, plantel, administrador, listar):  # noqa: F811
    _, normal, _ = administrador()
    plantel.cortes["membresias"] = "antes"
    assert fallo(listar(normal, **filtro)) == (503, "SERVICIO_NO_DISPONIBLE")
    # Lo que no depende de ese servicio sigue funcionando.
    plantel.cortes["membresias"] = "antes"
    assert listar(normal).status_code == listar(normal, rol="ADMIN_SISTEMA").status_code == 200


# --- Cliente ---


def fila(usuario_id, rol="PADRE", institucion_id=7, estado="ACTIVA"):
    return {"usuario_id": usuario_id, "rol": rol, "institucion_id": institucion_id, "estado": estado}


@pytest.fixture
def remoto(monkeypatch):
    """Responde cada página con lo que se le dé: `(estado, datos)`. Guarda las consultas."""
    llamadas = []

    def preparar(*respuestas):
        pendientes = list(respuestas)

        def pedir(metodo, url, headers, body):
            assert headers["X-Internal-Service-Token"] == settings.INTERNAL_SERVICE_TOKEN
            partes = urlsplit(url)
            llamadas.append((metodo, partes.path, dict(parse_qsl(partes.query)), body and json.loads(body)))
            estado, datos = pendientes.pop(0)
            return SimpleNamespace(status=estado, data=json.dumps(datos).encode())

        monkeypatch.setattr(internos, "_http", SimpleNamespace(request=pedir))
        return IdentidadesHttp("http://ids"), llamadas

    return preparar


def test_junta_todas_las_paginas(remoto):
    # Si el servidor entrega menos de lo pedido por página, igual se leen todas.
    cliente, llamadas = remoto(
        (200, {"count": 3, "results": [fila(1), fila(2)]}), (200, {"count": 3, "results": [fila(3)]})
    )
    assert [m.usuario_id for m in cliente.membresias(rol="PADRE", institucion_id=7)] == [1, 2, 3]
    ruta = "/api/v1/identidades/internos/membresias/"
    base = {"rol": "PADRE", "institucion_id": "7", "estado": "ACTIVA", "page_size": "100"}
    assert llamadas == [("GET", ruta, {**base, "page": p}, None) for p in ("1", "2")]


def test_busca_por_cuentas_tambien_las_inactivas(remoto):
    cliente, llamadas = remoto((200, {"count": 1, "results": [fila(3, estado="INACTIVA")]}))
    assert cliente.membresias(usuario_ids=[3, 8], solo_activas=False) == [Membresia(3, "PADRE", 7, False)]
    assert llamadas[0][2] == {"usuario_id": "3,8", "page": "1", "page_size": "100"}
    assert remoto((200, {"count": 0, "results": []}))[0].membresias(rol="PADRE") == []


@pytest.mark.parametrize("respuestas", [
    [(500, {})], [(400, {})], [(401, {})], [(404, {})], [(200, {})], [(200, [])],
    # El total cambia entre páginas, o falta la segunda.
    [(200, {"count": 2, "results": [fila(1)]}), (200, {"count": 3, "results": [fila(2)]})],
    [(200, {"count": 2, "results": [fila(1)]}), (404, {})],
    [(200, {"count": 2, "results": [fila(1)]}), (200, {"count": 2, "results": []})],
    # No aplicó el filtro.
    [(200, {"count": 1, "results": [fila(1, rol="GUARDIA")]})],
    [(200, {"count": 1, "results": [fila(1, institucion_id=8)]})],
    [(200, {"count": 1, "results": [fila(1, estado="INACTIVA")]})],
    # Filas fuera del contrato.
    [(200, {"count": 1, "results": [fila("1")]})], [(200, {"count": 1, "results": [fila(2**63)]})],
    [(200, {"count": 1, "results": [fila(True)]})], [(200, {"count": 1, "results": [fila(1, estado=None)]})],
    [(200, {"count": 1, "results": [None]})], [(200, {"count": None, "results": [fila(1)]})],
    [(200, {"count": "1", "results": [fila(1)]})],
])
def test_una_busqueda_incompleta_falla_cerrada(respuestas, remoto):
    with pytest.raises(ServicioNoDisponible):
        remoto(*respuestas)[0].membresias(rol="PADRE", institucion_id=7)


def test_un_filtro_enorme_pide_acotar_y_no_lee_todas_las_paginas(remoto):
    cliente, llamadas = remoto((200, {"count": 5001, "results": [fila(1)]}))
    with pytest.raises(FiltroDemasiadoAmplio):
        cliente.membresias(rol="PADRE")
    assert len(llamadas) == 1


def test_sustituir_llama_a_la_ruta_del_contrato(remoto):
    datos = {
        "institucion_id": 7, "anterior_usuario_id": 3, "nuevo_usuario_id": 8, "actor_id": 1, "ip_origen": "190.12.3.4",
    }
    cliente, llamadas = remoto((200, {}), (409, {}), (404, {}), (500, {}))
    cliente.sustituir_administrador(**datos)
    assert llamadas == [("POST", "/api/v1/identidades/internos/administradores/sustituir/", {}, datos)]
    for error in (Conflicto, ServicioNoDisponible, ServicioNoDisponible):
        with pytest.raises(error):
            cliente.sustituir_administrador(**datos)


def test_sin_configurar_todo_es_503():
    for llamada in (IdentidadesSinConfigurar().membresias, IdentidadesSinConfigurar().sustituir_administrador):
        with pytest.raises(ServicioNoDisponible):
            llamada()
