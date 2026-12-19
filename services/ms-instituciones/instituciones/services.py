"""Lógica de negocio de ms-instituciones y puerto fail-closed de provisión de cuenta inicial."""
import json
import logging
import re
from typing import Protocol
import urllib.error
import urllib.request

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from instituciones.eventos import (
    publicar_evento_auditoria,
    publicar_senal_revocacion_institucion,
    sincronizar_estado_institucion_redis,
)
from instituciones.models import Curso, Institucion, Puerta

logger = logging.getLogger(__name__)

ARGON2_MIN_MEMORY_COST = 19456
ARGON2_MIN_TIME_COST = 2
ARGON2_MIN_PARALLELISM = 1
_ARGON2ID_PARAMS_RE = re.compile(r"^argon2\$argon2id\$v=\d+\$m=(\d+),t=(\d+),p=(\d+)\$")


class EstadoInstitucionInvalidoError(ValueError):
    """Se lanza cuando una transición de estado de institución no es válida."""


class ConflictoInstitucionError(ValueError):
    """Se lanza ante colisiones de unicidad dentro de la institución."""


class ProvisionadorCuentaError(RuntimeError):
    """Se lanza cuando no se puede guardar o activar la cuenta del administrador escolar."""


@sensitive_variables("contrasena")
def derivar_hash_argon2id(contrasena: str) -> str:
    """Deriva un hash Argon2id verificado con parámetros mínimos OWASP (m>=19456, t>=2, p>=1)."""
    password_hash = make_password(contrasena, hasher="argon2")
    match = _ARGON2ID_PARAMS_RE.match(password_hash or "")
    if not match:
        raise RuntimeError("El hasher configurado no generó un hash Argon2id válido.")
    memoria, iteraciones, paralelismo = (int(grupo) for grupo in match.groups())
    if (
        memoria < ARGON2_MIN_MEMORY_COST
        or iteraciones < ARGON2_MIN_TIME_COST
        or paralelismo < ARGON2_MIN_PARALLELISM
    ):
        raise RuntimeError("Los parámetros de Argon2id no cumplen el mínimo requerido.")
    return password_hash


class ProvisionadorCuentaPort(Protocol):
    """Puerto para coordinar el alta y activación del primer Administrador Escolar con ms-auth."""

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int: ...

    def activar_postulante(self, *, institucion: Institucion) -> None: ...

    def compensar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
        correo: str | None = None,
    ) -> None: ...


class ProvisionadorNoDisponible:
    """Implementación fail-closed cuando ms-auth no está configurado."""

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede guardar la credencial del administrador escolar."
        )

    def activar_postulante(self, *, institucion: Institucion) -> None:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede activar la credencial del administrador escolar."
        )

    def compensar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
        correo: str | None = None,
    ) -> None:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede compensar la cuenta postulante."
        )


class HttpProvisionadorCuenta:
    """Adaptador HTTP hacia el endpoint interno de ms-auth para registrar y activar postulantes."""

    def __init__(self, base_url: str, *, timeout: float = 5.0, internal_token: str = "") -> None:
        token_limpio = internal_token.strip()
        if not token_limpio:
            raise ValueError("INTERNAL_SERVICE_TOKEN es obligatorio para HttpProvisionadorCuenta.")
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._internal_token = token_limpio

    def _post_json(self, path: str, payload: dict) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Internal-Service-Token": self._internal_token,
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(f"{self._base_url}{path}", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if not (200 <= resp.status < 300):
                    raise ProvisionadorCuentaError(
                        f"ms-auth respondió estado HTTP {resp.status} al provisionar la cuenta."
                    )
                raw = resp.read().decode("utf-8") or "{}"
                data = json.loads(raw)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            raise ProvisionadorCuentaError(
                "No se pudo comunicar con ms-auth para persistir o activar la credencial."
            ) from exc
        if not isinstance(data, dict):
            raise ProvisionadorCuentaError("Respuesta inválida de ms-auth al provisionar la cuenta.")
        return data

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int:
        if "contrasena" in admin_escolar:
            raise ValueError("No se permite enviar contraseña en claro al provisionador.")
        payload = {
            "institucion_id": institucion.pk,
            "correo": admin_escolar["correo"],
            "cedula": admin_escolar["cedula"],
            "nombres": admin_escolar["nombres"],
            "apellidos": admin_escolar["apellidos"],
            "telefono": admin_escolar.get("telefono", ""),
            "password_hash": admin_escolar["password_hash"],
            "contrasena_temporal": False,
        }
        data = self._post_json("/api/v1/auth/internos/postulantes/", payload)
        usuario_id = data.get("usuario_id") if data.get("usuario_id") is not None else data.get("id")
        if isinstance(usuario_id, bool) or not isinstance(usuario_id, int) or usuario_id <= 0:
            raise ProvisionadorCuentaError(
                "ms-auth no devolvió un identificador válido para el administrador postulado."
            )
        return usuario_id

    def activar_postulante(self, *, institucion: Institucion) -> None:
        payload = {
            "institucion_id": institucion.pk,
            "usuario_id": institucion.creada_por_id,
        }
        self._post_json(f"/api/v1/auth/internos/postulantes/{institucion.pk}/activar/", payload)

    def compensar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
        correo: str | None = None,
    ) -> None:
        payload = {
            "institucion_id": institucion_id,
            "usuario_id": usuario_id,
            "correo": correo,
        }
        self._post_json(f"/api/v1/auth/internos/postulantes/{institucion_id}/compensar/", payload)


_provisionador_cuenta: ProvisionadorCuentaPort | None = None


def get_provisionador_cuenta() -> ProvisionadorCuentaPort:
    if _provisionador_cuenta is not None:
        return _provisionador_cuenta
    ms_auth_url = getattr(settings, "MS_AUTH_URL", "").strip().rstrip("/")
    internal_token = getattr(settings, "INTERNAL_SERVICE_TOKEN", "").strip()
    if ms_auth_url and internal_token:
        return HttpProvisionadorCuenta(
            ms_auth_url,
            timeout=float(getattr(settings, "MS_AUTH_TIMEOUT_SECONDS", 5.0)),
            internal_token=internal_token,
        )
    if ms_auth_url and not internal_token:
        logger.error(
            "MS_AUTH_URL está definido pero INTERNAL_SERVICE_TOKEN está vacío; se deshabilita el provisionador (fail-closed)."
        )
    return ProvisionadorNoDisponible()


def set_provisionador_cuenta(provisionador: ProvisionadorCuentaPort | None) -> None:
    global _provisionador_cuenta
    _provisionador_cuenta = provisionador


def _compensar_postulante_seguro(
    prov: ProvisionadorCuentaPort,
    *,
    institucion_id: int,
    usuario_id: int | None = None,
    correo: str | None = None,
) -> None:
    if isinstance(prov, ProvisionadorNoDisponible):
        return
    try:
        prov.compensar_postulante(
            institucion_id=institucion_id,
            usuario_id=usuario_id,
            correo=correo,
        )
    except Exception:  # noqa: BLE001
        logger.error(
            "No se pudo compensar la cuenta postulante en ms-auth para institucion_id=%s (usuario_id=%s).",
            institucion_id,
            usuario_id,
            exc_info=True,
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


@sensitive_variables("datos", "admin_escolar", "contrasena")
def registrar_institucion(
    datos: dict,
    *,
    actor_id: int | None = None,
    ip_origen: str | None = None,
    provisionador: ProvisionadorCuentaPort | None = None,
) -> Institucion:
    """Registra una institución PENDIENTE exigiendo guardar el hash Argon2id de la credencial."""
    admin_escolar = datos["admin_escolar"]
    contrasena = admin_escolar["contrasena"]
    password_hash = derivar_hash_argon2id(contrasena)
    datos_admin_seguros = {
        "correo": admin_escolar["correo"].strip().lower(),
        "cedula": admin_escolar["cedula"].strip(),
        "nombres": admin_escolar["nombres"].strip(),
        "apellidos": admin_escolar["apellidos"].strip(),
        "telefono": (admin_escolar.get("telefono") or "").strip(),
        "password_hash": password_hash,
        "contrasena_temporal": False,
    }
    prov = provisionador or get_provisionador_cuenta()
    institucion_id_local: int | None = None
    creador_id: int | None = None
    registro_remoto_iniciado = False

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
            institucion_id_local = institucion.pk
            registro_remoto_iniciado = True
            creador_id = prov.registrar_postulante(
                institucion=institucion,
                admin_escolar=datos_admin_seguros,
            )
            if isinstance(creador_id, bool) or not isinstance(creador_id, int) or creador_id <= 0:
                creador_id = None
                raise ProvisionadorCuentaError(
                    "El provisionador no devolvió un identificador de usuario válido al registrar la postulación."
                )
            institucion.creada_por_id = creador_id
            institucion.save(update_fields=["creada_por_id"])
    except IntegrityError as exc:
        if registro_remoto_iniciado and institucion_id_local is not None:
            _compensar_postulante_seguro(
                prov,
                institucion_id=institucion_id_local,
                usuario_id=creador_id,
                correo=datos_admin_seguros["correo"],
            )
        raise ConflictoInstitucionError("Ya existe una institución registrada con ese RUC o correo.") from exc
    except Exception:
        if registro_remoto_iniciado and institucion_id_local is not None:
            _compensar_postulante_seguro(
                prov,
                institucion_id=institucion_id_local,
                usuario_id=creador_id,
                correo=datos_admin_seguros["correo"],
            )
        raise

    sincronizar_estado_institucion_redis(institucion.pk, institucion.estado, obligatorio=False)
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
        obligatorio=False,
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
            },
            obligatorio=False,
        )
        if isinstance(exc, ProvisionadorCuentaError):
            raise
        raise ProvisionadorCuentaError(
            "No se pudo activar la credencial del administrador escolar; se revirtió la aprobación."
        ) from exc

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
        estado_anterior = bloqueada.estado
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


def actualizar_mi_institucion(
    institucion: Institucion,
    datos: dict,
    *,
    actor_id: int | None,
    ip_origen: str | None = None,
) -> Institucion:
    requiere_step_up = bool({"retencion_foto_entrega_dias", "holgura_minutos"}.intersection(datos.keys()))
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
