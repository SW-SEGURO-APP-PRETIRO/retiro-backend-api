"""Vistas de auditoria tecnica/operativa (BE-4.2): aislamiento por rol y filtros de
GET /api/v1/auditoria/. Usa force_authenticate con un Usuario falso (igual que el resto
de la suite) para ejercitar la vista/permisos/queryset reales sin depender de Redis
ni de firmar JWT de verdad -- eso ya lo cubre shared/jwt_auth.py por su cuenta."""
import pytest
from rest_framework.test import APIClient

from core.management.commands.consumir_auditoria import _registrar

pytestmark = pytest.mark.django_db


class _Usuario:
    is_authenticated = True

    def __init__(self, id, rol, institucion_id=None):
        self.id = id
        self.rol = rol
        self.institucion_id = institucion_id


def _cliente(usuario):
    cliente = APIClient()
    cliente.force_authenticate(user=usuario)
    return cliente


@pytest.fixture
def eventos():
    _registrar(
        {
            "institucion_id": 4,
            "categoria": "OPERATIVA",
            "tipo": "retiro.confirmado",
            "actor_id": 1,
            "resultado": "EXITO",
        }
    )
    _registrar(
        {
            "institucion_id": 7,
            "categoria": "OPERATIVA",
            "tipo": "retiro.confirmado",
            "actor_id": 2,
            "resultado": "EXITO",
        }
    )
    _registrar(
        {
            "institucion_id": 0,
            "categoria": "TECNICA",
            "tipo": "auth.bloqueo",
            "actor_id": None,
            "resultado": "FALLO",
        }
    )


def test_admin_escolar_solo_ve_operativa_de_su_institucion(eventos):
    cliente = _cliente(_Usuario(id=1, rol="ADMIN_ESCOLAR", institucion_id=4))
    respuesta = cliente.get("/api/v1/auditoria/")

    assert respuesta.status_code == 200
    resultados = respuesta.json()["results"]
    assert len(resultados) == 1
    assert resultados[0]["institucion_id"] == 4
    assert resultados[0]["categoria"] == "OPERATIVA"


def test_admin_escolar_no_ve_eventos_tecnicos_ni_de_otra_institucion(eventos):
    cliente = _cliente(_Usuario(id=1, rol="ADMIN_ESCOLAR", institucion_id=4))
    respuesta = cliente.get("/api/v1/auditoria/")

    tipos = [e["tipo"] for e in respuesta.json()["results"]]
    assert "auth.bloqueo" not in tipos  # técnico, no le corresponde
    assert all(e["institucion_id"] == 4 for e in respuesta.json()["results"])


def test_admin_sistema_solo_ve_tecnica_y_globales(eventos):
    cliente = _cliente(_Usuario(id=99, rol="ADMIN_SISTEMA", institucion_id=None))
    respuesta = cliente.get("/api/v1/auditoria/")

    resultados = respuesta.json()["results"]
    tipos = [e["tipo"] for e in resultados]
    assert "auth.bloqueo" in tipos
    # No debe ver los eventos OPERATIVA de las instituciones 4 ni 7.
    assert "retiro.confirmado" not in tipos


def test_filtro_por_tipo(eventos):
    cliente = _cliente(_Usuario(id=1, rol="ADMIN_ESCOLAR", institucion_id=4))
    respuesta = cliente.get("/api/v1/auditoria/", {"tipo": "retiro.confirmado"})

    assert respuesta.status_code == 200
    assert all(e["tipo"] == "retiro.confirmado" for e in respuesta.json()["results"])


def test_filtro_por_resultado(eventos):
    cliente = _cliente(_Usuario(id=99, rol="ADMIN_SISTEMA", institucion_id=None))
    respuesta = cliente.get("/api/v1/auditoria/", {"resultado": "FALLO"})

    resultados = respuesta.json()["results"]
    assert len(resultados) == 1
    assert resultados[0]["resultado"] == "FALLO"


def test_filtro_resultado_invalido_da_400_no_500(eventos):
    cliente = _cliente(_Usuario(id=99, rol="ADMIN_SISTEMA", institucion_id=None))
    respuesta = cliente.get("/api/v1/auditoria/", {"resultado": "ALGO_RARO"})

    assert respuesta.status_code == 400


def test_filtro_fecha_invalida_da_400_no_500(eventos):
    cliente = _cliente(_Usuario(id=99, rol="ADMIN_SISTEMA", institucion_id=None))
    respuesta = cliente.get("/api/v1/auditoria/", {"fecha_desde": "no-es-una-fecha"})

    assert respuesta.status_code == 400


def test_filtro_fecha_imposible_da_400_no_500(eventos):
    """#39: "2026-02-30" tiene el formato correcto (YYYY-MM-DD) pero el día no
    existe; parse_date() lanzaba ValueError sin capturar y la vista daba 500."""
    cliente = _cliente(_Usuario(id=99, rol="ADMIN_SISTEMA", institucion_id=None))
    respuesta = cliente.get("/api/v1/auditoria/", {"fecha_desde": "2026-02-30"})

    assert respuesta.status_code == 400

    respuesta = cliente.get("/api/v1/auditoria/", {"fecha_hasta": "2026-02-30"})

    assert respuesta.status_code == 400


def test_filtro_por_rango_de_fechas(eventos):
    cliente = _cliente(_Usuario(id=99, rol="ADMIN_SISTEMA", institucion_id=None))
    respuesta = cliente.get("/api/v1/auditoria/", {"fecha_desde": "2000-01-01", "fecha_hasta": "2100-01-01"})

    assert respuesta.status_code == 200
    assert len(respuesta.json()["results"]) >= 1


def test_sin_rol_valido_no_puede_ver_auditoria(eventos):
    cliente = _cliente(_Usuario(id=1, rol="PADRE", institucion_id=4))
    respuesta = cliente.get("/api/v1/auditoria/")

    assert respuesta.status_code == 403


def test_detalle_con_claves_sensibles_se_sanitiza_al_guardar():
    """BE-4.2: el endpoint nunca debe exponer secretos en `detalle`, sin importar
    qué publique el otro extremo (defensa en profundidad, ver consumir_auditoria)."""
    _registrar(
        {
            "institucion_id": 4,
            "categoria": "OPERATIVA",
            "tipo": "usuario.login",
            "actor_id": 1,
            "resultado": "EXITO",
            "detalle": {"password": "no-debe-guardarse", "ip_cliente": "10.0.0.1"},
        }
    )

    cliente = _cliente(_Usuario(id=1, rol="ADMIN_ESCOLAR", institucion_id=4))
    respuesta = cliente.get("/api/v1/auditoria/")

    detalle = respuesta.json()["results"][0]["detalle"]
    assert "password" not in detalle
    assert "no-debe-guardarse" not in detalle


def test_detalle_con_secretos_anidados_tambien_se_sanitiza():
    """#39: _sanitizar_detalle solo limpiaba el primer nivel del diccionario;
    un secreto anidado (dentro de otro dict, o dentro de una lista) pasaba
    igual a la bitácora."""
    _registrar(
        {
            "institucion_id": 4,
            "categoria": "OPERATIVA",
            "tipo": "usuario.login",
            "actor_id": 1,
            "resultado": "EXITO",
            "detalle": {
                "datos": {"password": "no-debe-guardarse-anidado"},
                "intentos": [{"access_token": "no-debe-guardarse-en-lista"}],
            },
        }
    )

    cliente = _cliente(_Usuario(id=1, rol="ADMIN_ESCOLAR", institucion_id=4))
    respuesta = cliente.get("/api/v1/auditoria/")

    detalle = respuesta.json()["results"][0]["detalle"]
    assert "no-debe-guardarse-anidado" not in detalle
    assert "no-debe-guardarse-en-lista" not in detalle
