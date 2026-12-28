"""Casos de uso: aprobación, rechazo, suspensión, reactivación y edición de institución."""
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

from instituciones.eventos import (
    publicar_senal_revocacion_institucion,
    sincronizar_estado_institucion_redis,
)
from instituciones.models import Institucion
from instituciones.services.excepciones import (
    ConflictoInstitucionError,
    EstadoInstitucionInvalidoError,
    ProvisionadorCuentaError,
)
from instituciones.services.provisionador import (
    ProvisionadorCuentaPort,
    ProvisionadorNoDisponible,
    get_provisionador_cuenta,
)
from shared.event_bus import publicar_evento_auditoria

logger = logging.getLogger(__name__)

MOTIVO_RECONCILIACION_ACTIVACION = (
    "Reconciliación pendiente con ms-auth: fallo al activar y al desactivar credencial."
)


def _restaurar_institucion_y_redis(
    institucion_id: int,
    *,
    estado_anterior: str,
    motivo_anterior: str,
    resuelta_por_anterior: int | None,
    resuelta_en_anterior,
) -> None:
    try:
        with transaction.atomic():
            actual = Institucion.objects.select_for_update().get(pk=institucion_id)
            actual.estado = estado_anterior
            actual.motivo_estado = motivo_anterior
            actual.resuelta_por_id = resuelta_por_anterior
            actual.resuelta_en = resuelta_en_anterior
            actual.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])
    except Exception:  # noqa: BLE001
        logger.error(
            "No se pudo compensar el estado en BD de la institución %s hacia %s.",
            institucion_id,
            estado_anterior,
            exc_info=True,
        )
    sincronizar_estado_institucion_redis(institucion_id, estado_anterior, obligatorio=False)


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
        if not bloqueada.creada_por_id:
            raise ProvisionadorCuentaError(
                "La institución no tiene una cuenta de administrador postulante registrada para activar."
            )
        if isinstance(prov, ProvisionadorNoDisponible):
            raise ProvisionadorCuentaError(
                "El provisionador de cuentas (ms-auth) no está configurado; no se puede activar la credencial del administrador escolar."
            )

        estado_anterior = bloqueada.estado
        motivo_anterior = bloqueada.motivo_estado
        resuelta_por_anterior = bloqueada.resuelta_por_id
        resuelta_en_anterior = bloqueada.resuelta_en

        bloqueada.estado = Institucion.Estado.ACTIVA
        bloqueada.motivo_estado = ""
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])
        sincronizar_estado_institucion_redis(bloqueada.pk, bloqueada.estado, obligatorio=True)
        try:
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
                obligatorio=True,
            )
        except Exception:
            sincronizar_estado_institucion_redis(bloqueada.pk, estado_anterior, obligatorio=False)
            raise

    # Solo activar la credencial en ms-auth una vez confirmado el commit local.
    try:
        prov.activar_postulante(institucion=bloqueada)
    except Exception as exc:
        # Un fallo al activar puede ocurrir después de que ms-auth ya activó la cuenta:
        # se trata como resultado desconocido y se intenta desactivar explícitamente.
        credencial_revertida = False
        try:
            prov.desactivar_postulante(
                institucion_id=bloqueada.pk,
                usuario_id=bloqueada.creada_por_id,
            )
            credencial_revertida = True
        except Exception:  # noqa: BLE001
            logger.critical(
                "Estado desconocido tras fallo al activar y al desactivar la credencial en ms-auth "
                "para institucion_id=%s (usuario_id=%s). Requiere reconciliación.",
                bloqueada.pk,
                bloqueada.creada_por_id,
                exc_info=True,
            )

        if credencial_revertida:
            _restaurar_institucion_y_redis(
                bloqueada.pk,
                estado_anterior=estado_anterior,
                motivo_anterior=motivo_anterior,
                resuelta_por_anterior=resuelta_por_anterior,
                resuelta_en_anterior=resuelta_en_anterior,
            )
            publicar_evento_auditoria(
                institucion_id=bloqueada.pk,
                categoria="TECNICA",
                tipo="institucion.estado",
                actor_id=actor_id,
                ip_origen=ip_origen,
                resultado="FALLO",
                detalle={
                    "institucion_id": bloqueada.pk,
                    "estado": estado_anterior,
                    "accion": "APROBACION_REVERTIDA",
                    "credencial_revertida": True,
                },
                obligatorio=False,
            )
            if isinstance(exc, ProvisionadorCuentaError):
                raise
            raise ProvisionadorCuentaError(
                "No se pudo activar la credencial del administrador escolar; se desactivó y revirtió la aprobación."
            ) from exc

        _restaurar_institucion_y_redis(
            bloqueada.pk,
            estado_anterior=estado_anterior,
            motivo_anterior=MOTIVO_RECONCILIACION_ACTIVACION,
            resuelta_por_anterior=resuelta_por_anterior,
            resuelta_en_anterior=resuelta_en_anterior,
        )
        try:
            publicar_senal_revocacion_institucion(
                institucion_id=bloqueada.pk,
                estado=estado_anterior,
                accion="COMPENSACION_PENDIENTE",
                actor_id=actor_id,
                motivo=MOTIVO_RECONCILIACION_ACTIVACION,
                ip_origen=ip_origen,
            )
        except Exception:  # noqa: BLE001
            logger.error(
                "No se pudo emitir señal de revocación por reconciliación pendiente para institucion_id=%s.",
                bloqueada.pk,
                exc_info=True,
            )
        publicar_evento_auditoria(
            institucion_id=bloqueada.pk,
            categoria="TECNICA",
            tipo="institucion.estado",
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado="FALLO",
            detalle={
                "institucion_id": bloqueada.pk,
                "estado": estado_anterior,
                "accion": "APROBACION_ESTADO_DESCONOCIDO",
                "credencial_revertida": False,
                "requiere_reconciliacion": True,
            },
            obligatorio=False,
        )
        raise ProvisionadorCuentaError(
            "Resultado desconocido al activar la credencial en ms-auth y falló la desactivación compensatoria; "
            "la institución queda bloqueada en PENDIENTE y requiere reconciliación."
        ) from exc

    return bloqueada


def rechazar_institucion(
    institucion: Institucion,
    *,
    actor_id: int,
    motivo: str,
    ip_origen: str | None = None,
    provisionador: ProvisionadorCuentaPort | None = None,
) -> Institucion:
    motivo_limpio = motivo.strip()
    if not motivo_limpio:
        raise ValueError("El motivo es obligatorio para rechazar una institución.")

    prov = provisionador or get_provisionador_cuenta()

    with transaction.atomic():
        bloqueada = Institucion.objects.select_for_update().get(pk=institucion.pk)
        if bloqueada.estado != Institucion.Estado.PENDIENTE:
            raise EstadoInstitucionInvalidoError("Solo se pueden rechazar instituciones en estado PENDIENTE.")
        if bloqueada.creada_por_id and isinstance(prov, ProvisionadorNoDisponible):
            raise ProvisionadorCuentaError(
                "El provisionador de cuentas (ms-auth) no está configurado; no se puede compensar la cuenta postulante."
            )

        estado_anterior = bloqueada.estado
        motivo_anterior = bloqueada.motivo_estado
        resuelta_por_anterior = bloqueada.resuelta_por_id
        resuelta_en_anterior = bloqueada.resuelta_en

        bloqueada.estado = Institucion.Estado.RECHAZADA
        bloqueada.motivo_estado = motivo_limpio
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])
        sincronizar_estado_institucion_redis(bloqueada.pk, bloqueada.estado, obligatorio=True)
        try:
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
                obligatorio=True,
            )
        except Exception:
            sincronizar_estado_institucion_redis(bloqueada.pk, estado_anterior, obligatorio=False)
            raise

    # Compensar en ms-auth tras confirmar el commit local para liberar el correo postulante.
    if bloqueada.creada_por_id:
        try:
            prov.compensar_postulante(
                institucion_id=bloqueada.pk,
                usuario_id=bloqueada.creada_por_id,
            )
        except Exception as exc:
            _restaurar_institucion_y_redis(
                bloqueada.pk,
                estado_anterior=estado_anterior,
                motivo_anterior=motivo_anterior,
                resuelta_por_anterior=resuelta_por_anterior,
                resuelta_en_anterior=resuelta_en_anterior,
            )
            publicar_evento_auditoria(
                institucion_id=bloqueada.pk,
                categoria="TECNICA",
                tipo="institucion.estado",
                actor_id=actor_id,
                ip_origen=ip_origen,
                resultado="FALLO",
                detalle={
                    "institucion_id": bloqueada.pk,
                    "estado": estado_anterior,
                    "accion": "RECHAZO_REVERTIDO",
                    "motivo": motivo_limpio,
                },
                obligatorio=False,
            )
            if isinstance(exc, ProvisionadorCuentaError):
                raise
            raise ProvisionadorCuentaError(
                "No se pudo compensar la cuenta postulante en ms-auth; se revirtió el rechazo."
            ) from exc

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
        estado_anterior = bloqueada.estado
        motivo_anterior = bloqueada.motivo_estado
        resuelta_por_anterior = bloqueada.resuelta_por_id
        resuelta_en_anterior = bloqueada.resuelta_en

        bloqueada.estado = Institucion.Estado.SUSPENDIDA
        bloqueada.motivo_estado = motivo_limpio
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])
        sincronizar_estado_institucion_redis(bloqueada.pk, bloqueada.estado, obligatorio=True)
        try:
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
                obligatorio=True,
            )
        except Exception:
            sincronizar_estado_institucion_redis(bloqueada.pk, estado_anterior, obligatorio=False)
            raise

    # Emitir auth.revocaciones solo tras confirmar el commit local y Redis.
    try:
        publicar_senal_revocacion_institucion(
            institucion_id=bloqueada.pk,
            estado=bloqueada.estado,
            accion="SUSPENDIDA",
            actor_id=actor_id,
            motivo=motivo_limpio,
            ip_origen=ip_origen,
        )
    except Exception:
        _restaurar_institucion_y_redis(
            bloqueada.pk,
            estado_anterior=estado_anterior,
            motivo_anterior=motivo_anterior,
            resuelta_por_anterior=resuelta_por_anterior,
            resuelta_en_anterior=resuelta_en_anterior,
        )
        publicar_evento_auditoria(
            institucion_id=bloqueada.pk,
            categoria="TECNICA",
            tipo="institucion.estado",
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado="FALLO",
            detalle={
                "institucion_id": bloqueada.pk,
                "estado": estado_anterior,
                "accion": "SUSPENSION_REVERTIDA",
                "motivo": motivo_limpio,
            },
            obligatorio=False,
        )
        raise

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
        estado_anterior = bloqueada.estado
        motivo_anterior = bloqueada.motivo_estado
        resuelta_por_anterior = bloqueada.resuelta_por_id
        resuelta_en_anterior = bloqueada.resuelta_en

        bloqueada.estado = Institucion.Estado.ACTIVA
        bloqueada.motivo_estado = ""
        bloqueada.resuelta_por_id = actor_id
        bloqueada.resuelta_en = timezone.now()
        bloqueada.save(update_fields=["estado", "motivo_estado", "resuelta_por_id", "resuelta_en"])
        sincronizar_estado_institucion_redis(bloqueada.pk, bloqueada.estado, obligatorio=True)
        try:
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
                obligatorio=True,
            )
        except Exception:
            sincronizar_estado_institucion_redis(bloqueada.pk, estado_anterior, obligatorio=False)
            raise

    # Emitir auth.revocaciones solo tras confirmar el commit local y Redis.
    try:
        publicar_senal_revocacion_institucion(
            institucion_id=bloqueada.pk,
            estado=bloqueada.estado,
            accion="REACTIVADA",
            actor_id=actor_id,
            ip_origen=ip_origen,
        )
    except Exception:
        _restaurar_institucion_y_redis(
            bloqueada.pk,
            estado_anterior=estado_anterior,
            motivo_anterior=motivo_anterior,
            resuelta_por_anterior=resuelta_por_anterior,
            resuelta_en_anterior=resuelta_en_anterior,
        )
        publicar_evento_auditoria(
            institucion_id=bloqueada.pk,
            categoria="TECNICA",
            tipo="institucion.estado",
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado="FALLO",
            detalle={
                "institucion_id": bloqueada.pk,
                "estado": estado_anterior,
                "accion": "REACTIVACION_REVERTIDA",
            },
            obligatorio=False,
        )
        raise

    return bloqueada


CAMPOS_STEP_UP = frozenset(
    {
        "retencion_foto_entrega_dias",
        "holgura_minutos",
        "hora_apertura_qr",
        "duracion_anticipada_minutos",
        "margen_previo_minutos",
    }
)


def actualizar_mi_institucion(
    institucion: Institucion,
    datos: dict,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
) -> Institucion:
    requiere_step_up = bool(CAMPOS_STEP_UP.intersection(datos.keys()))
    try:
        with transaction.atomic():
            for campo, valor in datos.items():
                setattr(institucion, campo, valor.strip() if isinstance(valor, str) else valor)
            institucion.save()
            if requiere_step_up:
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
                    obligatorio=True,
                )
    except IntegrityError as exc:
        raise ConflictoInstitucionError("El RUC indicado ya pertenece a otra institución.") from exc

    if not requiere_step_up:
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
            obligatorio=False,
        )
    return institucion
