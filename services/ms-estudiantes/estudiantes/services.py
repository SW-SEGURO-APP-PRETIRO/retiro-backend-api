"""Lógica de negocio de ms-estudiantes: padrón, vínculos legales y fotos cifradas."""
import logging
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet

from estudiantes.cuidadores_client import get_cuidadores_client
from estudiantes.fotos import cifrar_foto_documento, descifrar_foto_documento
from estudiantes.identidades_client import PadrePerfilInvalidoError, get_identidades_client
from estudiantes.instituciones_client import CursoInvalidoError, get_instituciones_client
from estudiantes.models import Estudiante, RelacionPadreEstudiante
from estudiantes.storage import ObjectStorageError, get_object_storage
from shared.event_bus import publicar_evento_auditoria

logger = logging.getLogger(__name__)


class ConflictoEstudianteError(ValueError):
    """Conflicto de estado o unicidad en estudiantes o vínculos."""


class NoEncontradoError(LookupError):
    """Recurso no encontrado dentro de la institución."""


def filtrar_estudiantes(queryset: QuerySet[Estudiante], params) -> QuerySet[Estudiante]:
    for termino in (params.get("q") or "").split()[:5]:
        queryset = queryset.filter(
            Q(nombres__icontains=termino)
            | Q(apellidos__icontains=termino)
            | Q(cedula__icontains=termino)
        )
    estado = params.get("estado")
    if estado in (Estudiante.Estado.ACTIVO, Estudiante.Estado.INACTIVO):
        queryset = queryset.filter(estado=estado)
    curso_id = params.get("curso_id")
    if curso_id is not None and str(curso_id).isascii() and str(curso_id).isdigit():
        queryset = queryset.filter(curso_id=int(curso_id))
    return queryset


def estudiantes_sin_representante(institucion_id: int) -> QuerySet[Estudiante]:
    vinculos_vigentes = RelacionPadreEstudiante.objects.filter(
        institucion_id=institucion_id,
        estudiante_id=OuterRef("pk"),
        vigente=True,
    )
    return (
        Estudiante.objects.filter(institucion_id=institucion_id, estado=Estudiante.Estado.ACTIVO)
        .annotate(tiene_representante=Exists(vinculos_vigentes))
        .filter(tiene_representante=False)
        .order_by("apellidos", "nombres", "id")
    )


def _validar_curso_institucion(
    institucion_id: int,
    curso_id: int,
    *,
    auth_token: str | None = None,
) -> None:
    if not get_instituciones_client().curso_pertenece_a_institucion(
        institucion_id,
        curso_id,
        auth_token=auth_token,
    ):
        raise CursoInvalidoError("El curso indicado no existe, está inactivo o no pertenece a la institución.")


def _validar_padre_institucion(
    institucion_id: int,
    padre_perfil_id: int,
    *,
    auth_token: str | None = None,
) -> None:
    if not get_identidades_client().padre_pertenece_a_institucion(
        institucion_id,
        padre_perfil_id,
        auth_token=auth_token,
    ):
        raise PadrePerfilInvalidoError(
            "El perfil del representante no existe o no pertenece como PADRE activo a la institución."
        )


def _eliminar_con_reintento(
    storage,
    key: str,
    *,
    estudiante_id: int,
    institucion_id: int,
) -> None:
    ultimo_error: Exception | None = None
    for intento in range(2):
        try:
            storage.eliminar(key)
            return
        except Exception as exc:  # noqa: BLE001
            ultimo_error = exc
            if intento == 0:
                logger.warning(
                    "Reintentando eliminación de fotografía anterior key=%s del estudiante=%s (institucion=%s).",
                    key,
                    estudiante_id,
                    institucion_id,
                    exc_info=True,
                )
    logger.error(
        "No se pudo eliminar la fotografía anterior huérfana key=%s del estudiante=%s (institucion=%s); se revierte el reemplazo.",
        key,
        estudiante_id,
        institucion_id,
        exc_info=True,
    )
    raise ObjectStorageError(
        "No se pudo eliminar la fotografía anterior; se revirtió el reemplazo."
    ) from ultimo_error


def crear_estudiante(
    institucion_id: int,
    datos: dict,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
    auth_token: str | None = None,
) -> Estudiante:
    _validar_curso_institucion(institucion_id, datos["curso_id"], auth_token=auth_token)

    cedula = datos["cedula"].strip()
    if Estudiante.objects.filter(institucion_id=institucion_id, cedula=cedula).exists():
        raise ConflictoEstudianteError("Ya existe un estudiante con esa cédula en la institución.")

    estado_inicial = datos.get("estado", Estudiante.Estado.ACTIVO)
    try:
        with transaction.atomic():
            estudiante = Estudiante.objects.create(
                institucion_id=institucion_id,
                cedula=cedula,
                nombres=datos["nombres"].strip(),
                apellidos=datos["apellidos"].strip(),
                fecha_nacimiento=datos["fecha_nacimiento"],
                curso_id=datos["curso_id"],
                hora_salida_especial=datos.get("hora_salida_especial"),
                estado=estado_inicial,
            )
            if estado_inicial == Estudiante.Estado.INACTIVO:
                publicar_evento_auditoria(
                    institucion_id=institucion_id,
                    categoria="OPERATIVA",
                    tipo="estudiante.creado",
                    actor_id=actor_id,
                    ip_origen=ip_origen,
                    resultado="EXITO",
                    detalle={"estudiante_id": estudiante.pk, "curso_id": estudiante.curso_id},
                    obligatorio=True,
                )
    except IntegrityError as exc:
        raise ConflictoEstudianteError("Ya existe un estudiante con esa cédula en la institución.") from exc

    if estado_inicial != Estudiante.Estado.INACTIVO:
        publicar_evento_auditoria(
            institucion_id=institucion_id,
            categoria="OPERATIVA",
            tipo="estudiante.creado",
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado="EXITO",
            detalle={"estudiante_id": estudiante.pk, "curso_id": estudiante.curso_id},
            obligatorio=False,
        )
    return estudiante


def actualizar_estudiante(
    estudiante: Estudiante,
    datos: dict,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
    auth_token: str | None = None,
) -> Estudiante:
    if "curso_id" in datos:
        _validar_curso_institucion(
            estudiante.institucion_id,
            datos["curso_id"],
            auth_token=auth_token,
        )

    if "cedula" in datos:
        nueva_cedula = datos["cedula"].strip()
        if (
            Estudiante.objects.filter(institucion_id=estudiante.institucion_id, cedula=nueva_cedula)
            .exclude(pk=estudiante.pk)
            .exists()
        ):
            raise ConflictoEstudianteError("Ya existe otro estudiante con esa cédula en la institución.")

    inactivando = datos.get("estado") == Estudiante.Estado.INACTIVO
    clave_foto_a_borrar = estudiante.foto_key if inactivando and estudiante.foto_key else None
    storage = get_object_storage() if clave_foto_a_borrar else None
    respaldo_cifrado = storage.obtener(clave_foto_a_borrar) if storage and clave_foto_a_borrar else None
    borrado_en_storage = False

    try:
        with transaction.atomic():
            for campo, valor in datos.items():
                setattr(estudiante, campo, valor.strip() if isinstance(valor, str) else valor)
            if inactivando:
                estudiante.foto_key = None
            estudiante.save()
            if clave_foto_a_borrar and storage is not None:
                storage.eliminar(clave_foto_a_borrar)
                borrado_en_storage = True
            if inactivando:
                publicar_evento_auditoria(
                    institucion_id=estudiante.institucion_id,
                    categoria="OPERATIVA",
                    tipo="estudiante.inactivado",
                    actor_id=actor_id,
                    ip_origen=ip_origen,
                    resultado="EXITO",
                    detalle={
                        "estudiante_id": estudiante.pk,
                        "estado": estudiante.estado,
                        "foto_eliminada": bool(clave_foto_a_borrar),
                    },
                    obligatorio=True,
                )
    except IntegrityError as exc:
        if inactivando and clave_foto_a_borrar:
            estudiante.foto_key = clave_foto_a_borrar
        if borrado_en_storage and storage is not None and clave_foto_a_borrar and respaldo_cifrado is not None:
            try:
                storage.guardar(clave_foto_a_borrar, respaldo_cifrado)
            except Exception:  # noqa: BLE001
                logger.error(
                    "No se pudo restaurar la foto key=%s tras revertir inactivación del estudiante=%s (institucion=%s).",
                    clave_foto_a_borrar,
                    estudiante.pk,
                    estudiante.institucion_id,
                    exc_info=True,
                )
        raise ConflictoEstudianteError("Ya existe otro estudiante con esa cédula en la institución.") from exc
    except Exception:
        if inactivando and clave_foto_a_borrar:
            estudiante.foto_key = clave_foto_a_borrar
        if borrado_en_storage and storage is not None and clave_foto_a_borrar and respaldo_cifrado is not None:
            try:
                storage.guardar(clave_foto_a_borrar, respaldo_cifrado)
            except Exception:  # noqa: BLE001
                logger.error(
                    "No se pudo restaurar la foto key=%s tras revertir inactivación del estudiante=%s (institucion=%s).",
                    clave_foto_a_borrar,
                    estudiante.pk,
                    estudiante.institucion_id,
                    exc_info=True,
                )
        raise

    if not inactivando:
        publicar_evento_auditoria(
            institucion_id=estudiante.institucion_id,
            categoria="OPERATIVA",
            tipo="estudiante.actualizado",
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado="EXITO",
            detalle={
                "estudiante_id": estudiante.pk,
                "estado": estudiante.estado,
                "foto_eliminada": False,
            },
            obligatorio=False,
        )
    return estudiante


def cargar_foto_estudiante(
    estudiante: Estudiante,
    raw_bytes: bytes,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
) -> Estudiante:
    if estudiante.estado != Estudiante.Estado.ACTIVO:
        raise ConflictoEstudianteError("No se puede cargar fotografía a un estudiante inactivo.")

    ciphertext, mime_type = cifrar_foto_documento(raw_bytes, solo_png=False)
    nueva_key = f"instituciones/{estudiante.institucion_id}/estudiantes/{estudiante.pk}/{uuid.uuid4().hex}.fernet"
    clave_anterior = estudiante.foto_key

    storage = get_object_storage()
    storage.guardar(nueva_key, ciphertext)

    try:
        with transaction.atomic():
            estudiante.foto_key = nueva_key
            estudiante.save(update_fields=["foto_key"])
            if clave_anterior and clave_anterior != nueva_key:
                _eliminar_con_reintento(
                    storage,
                    clave_anterior,
                    estudiante_id=estudiante.pk,
                    institucion_id=estudiante.institucion_id,
                )
    except ObjectStorageError:
        estudiante.foto_key = clave_anterior
        try:
            storage.eliminar(nueva_key)
        except Exception:  # noqa: BLE001
            logger.error(
                "Clave nueva huérfana key=%s tras revertir reemplazo del estudiante=%s (institucion=%s).",
                nueva_key,
                estudiante.pk,
                estudiante.institucion_id,
                exc_info=True,
            )
        raise
    except Exception:
        estudiante.foto_key = clave_anterior
        try:
            storage.eliminar(nueva_key)
        except Exception:  # noqa: BLE001
            logger.error(
                "No se pudo limpiar la nueva clave key=%s tras fallo al persistir estudiante=%s (institucion=%s).",
                nueva_key,
                estudiante.pk,
                estudiante.institucion_id,
                exc_info=True,
            )
        raise

    publicar_evento_auditoria(
        institucion_id=estudiante.institucion_id,
        categoria="OPERATIVA",
        tipo="estudiante.foto_actualizada",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={"estudiante_id": estudiante.pk, "mime_type": mime_type},
        obligatorio=False,
    )
    return estudiante


def obtener_foto_estudiante_descifrada(estudiante: Estudiante) -> tuple[bytes, str]:
    if not estudiante.foto_key:
        raise NoEncontradoError("El estudiante no tiene fotografía registrada.")
    ciphertext = get_object_storage().obtener(estudiante.foto_key)
    return descifrar_foto_documento(ciphertext)


def eliminar_foto_estudiante(
    estudiante: Estudiante,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
) -> None:
    if not estudiante.foto_key:
        raise NoEncontradoError("El estudiante no tiene fotografía registrada.")
    clave_anterior = estudiante.foto_key
    storage = get_object_storage()
    respaldo_cifrado = storage.obtener(clave_anterior)
    borrado_en_storage = False
    try:
        with transaction.atomic():
            estudiante.foto_key = None
            estudiante.save(update_fields=["foto_key"])
            storage.eliminar(clave_anterior)
            borrado_en_storage = True
            publicar_evento_auditoria(
                institucion_id=estudiante.institucion_id,
                categoria="OPERATIVA",
                tipo="estudiante.foto_eliminada",
                actor_id=actor_id,
                ip_origen=ip_origen,
                resultado="EXITO",
                detalle={"estudiante_id": estudiante.pk},
                obligatorio=True,
            )
    except Exception:
        estudiante.foto_key = clave_anterior
        if borrado_en_storage:
            try:
                storage.guardar(clave_anterior, respaldo_cifrado)
            except Exception:  # noqa: BLE001
                logger.error(
                    "No se pudo restaurar la foto key=%s tras revertir eliminación del estudiante=%s (institucion=%s).",
                    clave_anterior,
                    estudiante.pk,
                    estudiante.institucion_id,
                    exc_info=True,
                )
        raise


def crear_relacion_padre_estudiante(
    institucion_id: int,
    *,
    padre_perfil_id: int,
    estudiante_id: int,
    actor_id: int | None,
    ip_origen: str | None = None,
    auth_token: str | None = None,
) -> RelacionPadreEstudiante:
    try:
        estudiante = Estudiante.objects.get(pk=estudiante_id, institucion_id=institucion_id)
    except Estudiante.DoesNotExist as exc:
        raise NoEncontradoError("El estudiante no existe en la institución.") from exc

    if estudiante.estado != Estudiante.Estado.ACTIVO:
        raise ConflictoEstudianteError("No se puede vincular un estudiante inactivo.")

    _validar_padre_institucion(institucion_id, padre_perfil_id, auth_token=auth_token)

    try:
        with transaction.atomic():
            existente = (
                RelacionPadreEstudiante.objects.select_for_update()
                .filter(padre_perfil_id=padre_perfil_id, estudiante=estudiante)
                .first()
            )
            if existente is not None:
                if existente.vigente:
                    raise ConflictoEstudianteError("El vínculo padre-estudiante ya está vigente.")
                existente.institucion_id = institucion_id
                existente.vigente = True
                existente.save(update_fields=["institucion_id", "vigente"])
                relacion = existente
            else:
                relacion = RelacionPadreEstudiante.objects.create(
                    institucion_id=institucion_id,
                    padre_perfil_id=padre_perfil_id,
                    estudiante=estudiante,
                    vigente=True,
                )
            get_cuidadores_client().autorizar_titular(
                institucion_id=institucion_id,
                estudiante_id=estudiante.pk,
                perfil_id=padre_perfil_id,
            )
    except IntegrityError as exc:
        raise ConflictoEstudianteError("El vínculo padre-estudiante ya está vigente.") from exc

    publicar_evento_auditoria(
        institucion_id=institucion_id,
        categoria="OPERATIVA",
        tipo="relacion_padre_estudiante.creada",
        actor_id=actor_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "relacion_id": relacion.pk,
            "estudiante_id": estudiante.pk,
            "padre_perfil_id": padre_perfil_id,
        },
        obligatorio=False,
    )
    return relacion


def revocar_relacion_padre_estudiante(
    relacion: RelacionPadreEstudiante,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
) -> RelacionPadreEstudiante:
    if not relacion.vigente:
        raise ConflictoEstudianteError("El vínculo padre-estudiante ya estaba revocado.")

    with transaction.atomic():
        relacion.vigente = False
        relacion.save(update_fields=["vigente"])
        publicar_evento_auditoria(
            institucion_id=relacion.institucion_id,
            categoria="OPERATIVA",
            tipo="relacion_padre_estudiante.revocada",
            actor_id=actor_id,
            ip_origen=ip_origen,
            resultado="EXITO",
            detalle={
                "relacion_id": relacion.pk,
                "estudiante_id": relacion.estudiante_id,
                "padre_perfil_id": relacion.padre_perfil_id,
            },
            obligatorio=True,
        )

    return relacion
