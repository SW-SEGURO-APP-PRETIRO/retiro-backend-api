import pytest
from rest_framework.test import APIRequestFactory, force_authenticate

from core.models import EventoAuditoria
from core.views import AuditoriaListView

pytestmark = pytest.mark.django_db


class _UsuarioFalso:
    is_authenticated = True

    def __init__(self, rol, institucion_id=None):
        self.rol = rol
        self.institucion_id = institucion_id


def _crear_evento(institucion_id, categoria, secuencia):
    return EventoAuditoria.objects.create(
        institucion_id=institucion_id,
        secuencia=secuencia,
        categoria=categoria,
        tipo="prueba",
        resultado=EventoAuditoria.Resultado.EXITO,
        hash_anterior="0" * 64,
        hash_propio=f"{institucion_id:016x}{secuencia:048x}",
    )


def _consultar(usuario):
    request = APIRequestFactory().get("/api/v1/auditoria/")
    force_authenticate(request, user=usuario)
    return AuditoriaListView.as_view()(request)


def test_admin_sistema_solo_ve_eventos_tecnicos_o_globales():
    _crear_evento(4, EventoAuditoria.Categoria.TECNICA, 1)
    _crear_evento(0, EventoAuditoria.Categoria.OPERATIVA, 2)
    _crear_evento(4, EventoAuditoria.Categoria.OPERATIVA, 3)

    respuesta = _consultar(_UsuarioFalso("ADMIN_SISTEMA"))

    assert respuesta.status_code == 200
    assert respuesta.data["count"] == 2
    assert {evento["categoria"] for evento in respuesta.data["results"]} == {
        EventoAuditoria.Categoria.TECNICA,
        EventoAuditoria.Categoria.OPERATIVA,
    }


def test_admin_escolar_solo_ve_eventos_operativos_de_su_institucion():
    _crear_evento(4, EventoAuditoria.Categoria.OPERATIVA, 1)
    _crear_evento(7, EventoAuditoria.Categoria.OPERATIVA, 1)
    _crear_evento(4, EventoAuditoria.Categoria.TECNICA, 2)
    _crear_evento(0, EventoAuditoria.Categoria.OPERATIVA, 2)

    respuesta = _consultar(_UsuarioFalso("ADMIN_ESCOLAR", institucion_id=4))

    assert respuesta.status_code == 200
    assert respuesta.data["count"] == 1
    assert respuesta.data["results"][0]["categoria"] == EventoAuditoria.Categoria.OPERATIVA
