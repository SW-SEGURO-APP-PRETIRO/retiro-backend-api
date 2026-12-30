"""Rutas que atiende ms-notificaciones."""
import pytest
from django.urls import Resolver404, resolve


@pytest.mark.parametrize(
    "ruta",
    ["salas/", "salas/general/", "salas/1/mensajes/", "mensajes/1/leido/", "contactos/", "conectados/"],
)
def test_el_chat_ya_no_se_sirve_aqui(ruta):
    """Lo atiende ms-chat (#43)."""
    with pytest.raises(Resolver404):
        resolve(f"/api/v1/chat/{ruta}")


@pytest.mark.parametrize("ruta", ["", "leidas/", "1/leida/", "dispositivos-fcm/"])
def test_las_rutas_de_notificaciones_siguen(ruta):
    assert resolve(f"/api/v1/notificaciones/{ruta}")
