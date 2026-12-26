"""Nombre del plantel, que vive en `ms-instituciones`. Lo pide la política de contraseñas."""
from django.conf import settings

from cuentas import internos
from cuentas.errores import ServicioNoDisponible


def nombre(institucion_id: int) -> str:
    """Si no se puede saber, falla: aceptar la clave sin comprobarla incumpliría FIA_SOS.1."""
    if not settings.MS_INSTITUCIONES_URL:
        raise ServicioNoDisponible
    url = f"{settings.MS_INSTITUCIONES_URL}/api/v1/instituciones/internos/{institucion_id}/nombre/"
    _, datos = internos.pedir("GET", url)
    valor = datos.get("nombre") if isinstance(datos, dict) else None
    if not isinstance(valor, str) or not valor.strip():
        raise ServicioNoDisponible
    return valor
