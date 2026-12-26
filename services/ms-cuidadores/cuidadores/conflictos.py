"""Conflictos entre los datos con que dos padres registraron a un mismo fijo (BE-2.5).

Solo los consulta el colegio, que debe verificar a la persona antes de resolver. Las reglas
están en `services.py`: `exigir_sin_conflicto` y `resolver_conflicto`.
"""
from django.db.models import QuerySet

from cuidadores.models import PropuestaFijo
from cuidadores.services import PermisoDenegado, PropuestaNoEncontrada, descifrar_correo


def visibles(actor) -> QuerySet[PropuestaFijo]:
    """Los abiertos del plantel. Leer no exige `step_up`."""
    if actor.rol != "ADMIN_ESCOLAR" or not actor.institucion_id:
        raise PermisoDenegado("Su rol no permite consultar conflictos.")
    return PropuestaFijo.objects.filter(
        cuidador__institucion_id=actor.institucion_id, estado=PropuestaFijo.Estado.CONFLICTO
    ).select_related("cuidador")


def obtener(actor, propuesta_id: int) -> PropuestaFijo:
    propuesta = visibles(actor).filter(pk=propuesta_id).first()
    if propuesta is None:
        raise PropuestaNoEncontrada("El conflicto no existe.")
    return propuesta


def correo_registrado(cuidador_id: int) -> str | None:
    """Correo que recibirá la clave del fijo. `None` si la cuenta ya existe o no hay datos válidos."""
    valida = (
        PropuestaFijo.objects.filter(cuidador_id=cuidador_id, estado=PropuestaFijo.Estado.VALIDA)
        .exclude(correo_cifrado="")
        .order_by("pk")
        .first()
    )
    return valida and descifrar_correo(valida)
