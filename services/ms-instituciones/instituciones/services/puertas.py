"""Casos de uso de gestión de puertas físicas (baja lógica para preservar integridad referencial)."""
from django.db import IntegrityError, transaction

from instituciones.models import Puerta
from instituciones.services.excepciones import ConflictoInstitucionError
from shared.event_bus import publicar_evento_auditoria


def guardar_puerta(
    institucion_id: int,
    datos: dict,
    *,
    puerta: Puerta | None = None,
    actor_id: int | None = None,
    ip_origen: str | None = None,
) -> Puerta:
    nombre = datos.get("nombre", puerta.nombre if puerta else None)
    qs = Puerta.objects.filter(institucion_id=institucion_id, nombre=nombre)
    if puerta is not None:
        qs = qs.exclude(pk=puerta.pk)
    if qs.exists():
        raise ConflictoInstitucionError("Ya existe una puerta con ese nombre en la institución.")

    try:
        with transaction.atomic():
            if puerta is None:
                puerta_guardada = Puerta.objects.create(institucion_id=institucion_id, **datos)
                tipo_evento = "puerta.creada"
            else:
                for campo, valor in datos.items():
                    setattr(puerta, campo, valor)
                puerta.save()
                puerta_guardada = puerta
                tipo_evento = "puerta.actualizada"
    except IntegrityError as exc:
        raise ConflictoInstitucionError("Ya existe una puerta con ese nombre en la institución.") from exc

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo=tipo_evento,
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"puerta_id": puerta_guardada.pk, "nombre": puerta_guardada.nombre},
    )
    return puerta_guardada


def eliminar_puerta(
    puerta: Puerta,
    *,
    actor_id: int | None = None,
    ip_origen: str | None = None,
) -> None:
    """Desactiva lógicamente la puerta para evitar referencias huérfanas desde otros servicios."""
    institucion_id = puerta.institucion_id
    puerta_id = puerta.pk
    nombre = puerta.nombre
    with transaction.atomic():
        if puerta.activa:
            puerta.activa = False
            puerta.save(update_fields=["activa"])

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo="puerta.desactivada",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"puerta_id": puerta_id, "nombre": nombre, "activa": False},
    )
