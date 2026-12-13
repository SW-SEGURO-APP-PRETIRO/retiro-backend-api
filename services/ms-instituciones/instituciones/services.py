"""Lógica de negocio de ms-instituciones y puerto desacoplado de provisión de cuenta inicial."""
from typing import Protocol

from django.db import IntegrityError, transaction
from django.utils import timezone

from instituciones.eventos import publicar_evento_auditoria
from instituciones.models import Curso, Institucion, Puerta


class EstadoInstitucionInvalidoError(ValueError):
    """Se lanza cuando una transición de estado de institución no es válida."""


class ConflictoInstitucionError(ValueError):
    """Se lanza ante colisiones de unicidad dentro de la institución."""


class ProvisionadorCuentaPort(Protocol):
    """Puerto para coordinar el alta/activación del Administrador Escolar cuando ms-auth publique contrato."""

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int | None: ...

    def activar_postulante(self, *, institucion: Institucion) -> None: ...


class NoOpProvisionadorCuenta:
    """Implementación por defecto mientras ms-auth/ms-identidades no publiquen contrato HTTP."""

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int | None:
        return None

    def activar_postulante(self, *, institucion: Institucion) -> None:
        return None


_provisionador_cuenta: ProvisionadorCuentaPort = NoOpProvisionadorCuenta()


def get_provisionador_cuenta() -> ProvisionadorCuentaPort:
    return _provisionador_cuenta


def set_provisionador_cuenta(provisionador: ProvisionadorCuentaPort) -> None:
    global _provisionador_cuenta
    _provisionador_cuenta = provisionador


def registrar_institucion(
    datos: dict,
    *,
    actor_id: int | None = None,
    ip_origen: str | None = None,
    provisionador: ProvisionadorCuentaPort | None = None,
) -> Institucion:
    """Registra una institución en estado PENDIENTE sin verificación previa de correo."""
    admin_escolar = datos["admin_escolar"]
    prov = provisionador or get_provisionador_cuenta()

    try:
        with transaction.atomic():
            institucion = Institucion.objects.create(
                nombre=datos["nombre"].strip(),
                ruc=datos["ruc"].strip(),
                direccion=datos["direccion"].strip(),
                telefono=datos["telefono"].strip(),
                correo=datos["correo"].strip().lower(),
                responsable=datos["responsable"].strip(),
                estado=Institucion.Estado.PENDIENTE,
                zona_horaria="America/Guayaquil",
                retencion_foto_entrega_dias=90,
                holgura_minutos=30,
                creada_por_id=actor_id,
            )
            creador_id = prov.registrar_postulante(institucion=institucion, admin_escolar=admin_escolar)
            if creador_id is not None:
                institucion.creada_por_id = int(creador_id)
                institucion.save(update_fields=["creada_por_id"])
    except IntegrityError as exc:
        raise ConflictoInstitucionError("Ya existe una institución registrada con ese RUC o correo.") from exc

    publicar_evento_auditoria(
        institucion_id=institucion.pk,
        categoria="TECNICA",
        tipo="institucion.estado",
        actor_id=institucion.creada_por_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": institucion.pk,
            "estado": institucion.estado,
            "accion": "POSTULADA",
            "ruc": institucion.ruc,
        },
    )
    return institucion


def aprobar_institucion(
    institucion: Institucion,
    *,
    actor_id: int,
    ip_origen: str | None = None,
    provisionador: ProvisionadorCuentaPort | None = None,
) -> Institucion:
    prov = provisionador or get_provisionador_cuenta()

    with transaction.atomic():
        bloqueada = Institucion.objects.select_for_update().get(pk=institucion.pk)
        if bloqueada.estado != Institucion.Estado.PENDIENTE:
            raise EstadoInstitucionInvalidoError("Solo se pueden aprobar instituciones en estado PENDIENTE.")
        bloqueada.estado = Institucion.Estado.ACTIVA
        bloqueada.motivo_estado = ""
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])
        prov.activar_postulante(institucion=bloqueada)

    publicar_evento_auditoria(
        institucion_id=bloqueada.pk,
        categoria="TECNICA",
        tipo="institucion.estado",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": bloqueada.pk,
            "estado": bloqueada.estado,
            "accion": "APROBADA",
        },
    )
    return bloqueada


def rechazar_institucion(
    institucion: Institucion,
    *,
    actor_id: int,
    motivo: str,
    ip_origen: str | None = None,
) -> Institucion:
    motivo_limpio = motivo.strip()
    if not motivo_limpio:
        raise ValueError("El motivo es obligatorio para rechazar una institución.")

    with transaction.atomic():
        bloqueada = Institucion.objects.select_for_update().get(pk=institucion.pk)
        if bloqueada.estado != Institucion.Estado.PENDIENTE:
            raise EstadoInstitucionInvalidoError("Solo se pueden rechazar instituciones en estado PENDIENTE.")
        bloqueada.estado = Institucion.Estado.RECHAZADA
        bloqueada.motivo_estado = motivo_limpio
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])

    publicar_evento_auditoria(
        institucion_id=bloqueada.pk,
        categoria="TECNICA",
        tipo="institucion.estado",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": bloqueada.pk,
            "estado": bloqueada.estado,
            "accion": "RECHAZADA",
            "motivo": motivo_limpio,
        },
    )
    return bloqueada


def suspender_institucion(
    institucion: Institucion,
    *,
    actor_id: int,
    motivo: str,
    ip_origen: str | None = None,
) -> Institucion:
    motivo_limpio = motivo.strip()
    if not motivo_limpio:
        raise ValueError("El motivo es obligatorio para suspender una institución.")

    with transaction.atomic():
        bloqueada = Institucion.objects.select_for_update().get(pk=institucion.pk)
        if bloqueada.estado != Institucion.Estado.ACTIVA:
            raise EstadoInstitucionInvalidoError("Solo se pueden suspender instituciones en estado ACTIVA.")
        bloqueada.estado = Institucion.Estado.SUSPENDIDA
        bloqueada.motivo_estado = motivo_limpio
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])

    publicar_evento_auditoria(
        institucion_id=bloqueada.pk,
        categoria="TECNICA",
        tipo="institucion.estado",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": bloqueada.pk,
            "estado": bloqueada.estado,
            "accion": "SUSPENDIDA",
            "motivo": motivo_limpio,
        },
    )
    return bloqueada


def reactivar_institucion(
    institucion: Institucion,
    *,
    actor_id: int,
    ip_origen: str | None = None,
) -> Institucion:
    with transaction.atomic():
        bloqueada = Institucion.objects.select_for_update().get(pk=institucion.pk)
        if bloqueada.estado != Institucion.Estado.SUSPENDIDA:
            raise EstadoInstitucionInvalidoError("Solo se pueden reactivar instituciones en estado SUSPENDIDA.")
        bloqueada.estado = Institucion.Estado.ACTIVA
        bloqueada.motivo_estado = ""
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])

    publicar_evento_auditoria(
        institucion_id=bloqueada.pk,
        categoria="TECNICA",
        tipo="institucion.estado",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": bloqueada.pk,
            "estado": bloqueada.estado,
            "accion": "REACTIVADA",
        },
    )
    return bloqueada


def actualizar_mi_institucion(
    institucion: Institucion,
    datos: dict,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
) -> Institucion:
    try:
        with transaction.atomic():
            for campo, valor in datos.items():
                setattr(institucion, campo, valor.strip() if isinstance(valor, str) else valor)
            institucion.save()
    except IntegrityError as exc:
        raise ConflictoInstitucionError("El RUC indicado ya pertenece a otra institución.") from exc

    publicar_evento_auditoria(
        institucion_id=institucion.pk,
        categoria="OPERATIVA",
        tipo="institucion.actualizada",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": institucion.pk,
            "campos_actualizados": sorted(datos.keys()),
        },
    )
    return institucion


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
    institucion_id = curso.institucion_id
    curso_id = curso.pk
    nombre = curso.nombre
    with transaction.atomic():
        curso.delete()

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo="curso.eliminado",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"curso_id": curso_id, "nombre": nombre},
    )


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
    institucion_id = puerta.institucion_id
    puerta_id = puerta.pk
    nombre = puerta.nombre
    with transaction.atomic():
        puerta.delete()

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo="puerta.eliminada",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"puerta_id": puerta_id, "nombre": nombre},
    )
