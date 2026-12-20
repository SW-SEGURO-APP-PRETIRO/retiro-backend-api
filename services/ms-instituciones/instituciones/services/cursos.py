"""Casos de uso de gestión de cursos (baja lógica para preservar integridad referencial)."""
from django.db import IntegrityError, transaction

from instituciones.models import Curso
from instituciones.services.excepciones import ConflictoInstitucionError
from shared.event_bus import publicar_evento_auditoria


def obtener_curso_de_institucion(institucion_id: int, curso_id: int) -> Curso:
    """Obtiene un curso acotado siempre a `(institucion_id, id)`; nunca consultar solo por `pk`."""
    return Curso.objects.get(pk=curso_id, institucion_id=institucion_id)


def guardar_curso(
    institucion_id: int,
    datos: dict,
    *,
    curso: Curso | None = None,
    actor_id: int | None = None,
    ip_origen: str | None = None,
) -> Curso:
    nombre = datos.get("nombre", curso.nombre if curso else None)
    qs = Curso.objects.filter(institucion_id=institucion_id, nombre=nombre)
    if curso is not None:
        qs = qs.exclude(pk=curso.pk)
    if qs.exists():
        raise ConflictoInstitucionError("Ya existe un curso con ese nombre en la institución.")

    try:
        with transaction.atomic():
            if curso is None:
                curso_guardado = Curso.objects.create(institucion_id=institucion_id, **datos)
                tipo_evento = "curso.creado"
            else:
                for campo, valor in datos.items():
                    setattr(curso, campo, valor)
                curso.save()
                curso_guardado = curso
                tipo_evento = "curso.actualizado"
    except IntegrityError as exc:
        raise ConflictoInstitucionError("Ya existe un curso con ese nombre en la institución.") from exc

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo=tipo_evento,
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"curso_id": curso_guardado.pk, "nombre": curso_guardado.nombre},
    )
    return curso_guardado


def eliminar_curso(
    curso: Curso,
    *,
    actor_id: int | None = None,
    ip_origen: str | None = None,
) -> None:
    """Desactiva lógicamente el curso para evitar referencias huérfanas desde ms-estudiantes."""
    institucion_id = curso.institucion_id
    curso_id = curso.pk
    nombre = curso.nombre
    with transaction.atomic():
        if curso.activo:
            curso.activo = False
            curso.save(update_fields=["activo"])

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo="curso.desactivado",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"curso_id": curso_id, "nombre": nombre, "activo": False},
    )
