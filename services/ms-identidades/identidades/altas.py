"""Alta de padre, guardia y administrador escolar adicional, con cuenta propia y clave temporal por correo.

BE-1.8 (padre y guardia) y BE-1.9 (otro `ADMIN_ESCOLAR` del mismo plantel, sin abrir una postulación).
El cuidador fijo (BE-2.4) usa la misma alta: la pide `ms-cuidadores` al aprobarlo, con el JWT del administrador.

1. Se valida todo antes de tocar otro servicio: permiso con `step_up`, datos, jornada y foto.
2. `ms-auth` crea la cuenta `PENDIENTE` (nadie puede ingresar con ella).
3. Aquí se guardan, juntos, el perfil y la membresía; la foto del padre va cifrada a MinIO.
4. `ms-auth` activa la cuenta y envía la clave temporal. La clave nunca pasa por este servicio.

Si el paso 4 falla, el alta queda guardada con la cuenta todavía `PENDIENTE`: repetir la misma
alta, con el mismo correo y la misma cédula, solo vuelve a pedir el envío de la clave.
"""
import logging
import uuid
from datetime import time

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from identidades import almacen as almacenes
from identidades import cuentas_auth
from identidades.errores import ServicioNoDisponible
from identidades.models import MembresiaInstitucion, PerfilPersona
from identidades.services import (
    ConflictoMembresia,
    Estado,
    ReautenticacionRequerida,
    Rol,
    _administradores_activos,
    _exigir_activo,
    alta_membresia,
)
from shared.event_bus import publicar_evento_auditoria
from shared.fotos_documento import FotoDocumentoInvalidaError, cifrar_foto_documento

EVENTO_CREADA = "membresia.creada"
# Valor de `clave_temporal` en la respuesta cuando no se envió clave porque la cuenta ya estaba activa.
CUENTA_ACTIVA = "CUENTA_ACTIVA"
PREFIJO_FOTO = "identidades/padres/"

logger = logging.getLogger(__name__)


class ClaveNoEnviada(ServicioNoDisponible):
    """El alta quedó guardada, pero `ms-auth` no confirmó el envío de la clave temporal."""

    mensaje = (
        "El alta quedó guardada, pero no se pudo enviar la clave temporal. "
        "Repita la misma alta para volver a enviarla."
    )


def alta_padre(actor, *, correo: str, foto_documento: bytes, ip_origen: str | None = None, **persona):
    """La foto del documento es obligatoria: la entrega el padre en el colegio."""
    return _alta(actor, rol=Rol.PADRE, correo=correo, persona=persona, foto=foto_documento, ip_origen=ip_origen)


def alta_guardia(
    actor,
    *,
    correo: str,
    puerta_id: int,
    hora_inicio: time,
    hora_fin: time,
    dias_semana: list[int],
    ip_origen: str | None = None,
    **persona,
):
    jornada = {"puerta_id": puerta_id, "hora_inicio": hora_inicio, "hora_fin": hora_fin, "dias_semana": dias_semana}
    return _alta(actor, rol=Rol.GUARDIA, correo=correo, persona=persona, jornada=jornada, ip_origen=ip_origen)



def alta_administrador(actor, *, correo: str, ip_origen: str | None = None, **persona):
    """Otro administrador del plantel del actor (BE-1.9). No pasa por `ms-instituciones`: el plantel
    ya está aprobado, y la cuenta nace con clave temporal, no con la que eligió un postulante.
    """
    return _alta(actor, rol=Rol.ADMIN_ESCOLAR, correo=correo, persona=persona, ip_origen=ip_origen)



def alta_cuidador_fijo(actor, *, correo: str, ip_origen: str | None = None, **persona):
    """Cuenta del cuidador fijo que el colegio acaba de aprobar en `ms-cuidadores` (BE-2.4).

    Sin foto: la del documento del fijo ya la guarda `ms-cuidadores`. Repetirla con los mismos
    datos devuelve la misma membresía y reenvía la clave; con otro correo o la cédula de otra
    persona, 409.
    """
    return _alta(actor, rol=Rol.CUIDADOR_FIJO, correo=correo, persona=persona, ip_origen=ip_origen)


def _alta(actor, *, rol, correo, persona, jornada=None, foto=None, ip_origen=None):
    """Devuelve `(membresia, creada)`. `creada` es False cuando solo se reenvió la clave."""
    jornada = jornada or {}
    _exigir_permiso(actor)
    foto_cifrada = _validar(actor, rol, persona, jornada, foto)

    try:
        usuario_id = cuentas_auth.cuentas().crear(correo)
    except cuentas_auth.CorreoConCuenta as exc:
        return _cuenta_ya_activa(actor, rol, persona, exc), False
    perfil = PerfilPersona.objects.filter(usuario_id=usuario_id).first()
    if perfil is None:
        membresia = _guardar(actor, usuario_id, rol, persona, jornada, foto_cifrada, ip_origen)
        creada = True
    else:
        membresia = _alta_repetida(actor, perfil, rol, persona, jornada)
        creada = False

    try:
        cuentas_auth.cuentas().activar(usuario_id)
    except ServicioNoDisponible as exc:
        logger.warning("Alta guardada sin clave enviada. cuenta=%s membresia=%s", usuario_id, membresia.pk)
        raise ClaveNoEnviada from exc
    return membresia, creada


def _exigir_permiso(actor) -> None:
    """Mismo orden que `services._autorizar`, sin bloquear filas: aquí todavía no hay transacción."""
    activos = _administradores_activos(actor)
    if actor.step_up is not True:
        raise ReautenticacionRequerida("La operación exige reautenticación.")
    _exigir_activo(actor, activos)


def _validar(actor, rol, persona, jornada, foto) -> bytes | None:
    """Rechaza datos inválidos antes de crear la cuenta en `ms-auth`, para no dejarla huérfana."""
    PerfilPersona(usuario_id=1, **persona).full_clean(validate_unique=False, validate_constraints=False)
    MembresiaInstitucion(
        usuario_id=1, institucion_id=actor.institucion_id, rol=rol, **_jornada_en_tabla(jornada)
    ).full_clean(validate_unique=False, validate_constraints=False)

    # La cédula ya registrada solo se acepta si es la de una alta igual que se está repitiendo.
    otro = PerfilPersona.objects.filter(cedula=persona["cedula"]).first()
    if otro is not None and not _membresia_activa(otro.usuario_id, actor.institucion_id, rol).exists():
        raise ConflictoMembresia("La cédula ya está registrada.")

    if rol != Rol.PADRE:
        return None
    # Sin almacén ni llave se responde 503 aquí, antes de crear la cuenta en ms-auth.
    if isinstance(almacenes.almacen(), almacenes.AlmacenSinConfigurar):
        logger.error("Falta MINIO_ENDPOINT_URL: no se puede guardar la foto del documento.")
        raise ServicioNoDisponible
    if not settings.FERNET_KEY:
        logger.error("Falta FERNET_KEY: no se puede cifrar la foto del documento.")
        raise ServicioNoDisponible
    try:
        cifrada, _ = cifrar_foto_documento(foto)
    except FotoDocumentoInvalidaError as exc:
        raise ValidationError({"foto_documento": str(exc)}) from exc
    except ValueError as exc:
        # Va después: FotoDocumentoInvalidaError también es ValueError. Aquí es la llave la que no sirve.
        logger.error("FERNET_KEY no es una llave Fernet válida.")
        raise ServicioNoDisponible from exc
    return cifrada


def _guardar(actor, usuario_id, rol, persona, jornada, foto_cifrada, ip_origen) -> MembresiaInstitucion:
    clave_foto = ""
    if foto_cifrada is not None:
        clave_foto = f"{PREFIJO_FOTO}{uuid.uuid4().hex}"
        almacenes.almacen().guardar(clave_foto, foto_cifrada)
    try:
        with transaction.atomic():
            try:
                with transaction.atomic():
                    PerfilPersona.objects.create(usuario_id=usuario_id, foto_documento_key=clave_foto, **persona)
            except IntegrityError as exc:
                # Otra alta guardó la misma cédula o la misma cuenta entre la validación y este punto.
                raise ConflictoMembresia("La cuenta o la cédula ya están registradas.") from exc
            # Repite el permiso, ahora bloqueando a los administradores, y aplica las reglas de siempre.
            membresia = alta_membresia(actor, usuario_id=usuario_id, rol=rol, **jornada)
            evento = {
                "institucion_id": membresia.institucion_id,
                "actor_id": int(actor.id),
                "ip_origen": ip_origen,
                "detalle": {"membresia_id": membresia.pk, "usuario_id": usuario_id, "rol": rol},
            }
            transaction.on_commit(
                lambda: publicar_evento_auditoria(categoria="OPERATIVA", tipo=EVENTO_CREADA, **evento)
            )
    except Exception:
        if clave_foto:
            _borrar_foto(clave_foto)
        raise
    return membresia


def _alta_repetida(actor, perfil: PerfilPersona, rol, persona, jornada) -> MembresiaInstitucion:
    """La cuenta sigue `PENDIENTE` y ya tiene perfil: solo vale si es la misma alta, en el mismo plantel.

    Con otros nombres, teléfono o jornada también es conflicto: responder 200 dejaría creer que se
    guardaron los datos nuevos. Para corregirlos, se edita la membresía o el perfil ya creados.
    """
    membresia = _membresia_activa(perfil.usuario_id, actor.institucion_id, rol).first()
    if membresia is None or perfil.cedula != persona["cedula"]:
        # No dice con qué datos ni en qué plantel: puede ser otro.
        raise ConflictoMembresia("El correo ya está registrado con otros datos.")
    guardados = {campo: getattr(perfil, campo) for campo in persona} | {
        campo: getattr(membresia, campo) for campo in ("puerta_id", "hora_inicio", "hora_fin", "dias_semana")
    }
    if guardados != {**persona, **_jornada_en_tabla(jornada)}:
        raise ConflictoMembresia("Esta alta ya está guardada con otros datos. Repítala con los mismos datos.")
    return membresia


def _cuenta_ya_activa(actor, rol, persona, conflicto) -> MembresiaInstitucion:
    """El fijo ya tiene su cuenta activa: `ms-cuidadores` repite el alta porque no recibió el `perfil_id`.

    Solo para `CUIDADOR_FIJO`, como se acordó en #27: esa cuenta debe tener el perfil con la misma cédula y
    los mismos datos, y la membresía `CUIDADOR_FIJO` activa en este plantel. No se reenvía la clave: la
    cuenta ya la usó o la tiene vigente. Si algo no coincide, sigue el 409: el correo puede ser de otra persona.
    """
    if rol != Rol.CUIDADOR_FIJO or conflicto.usuario_id is None:
        raise conflicto
    perfil = PerfilPersona.objects.filter(usuario_id=conflicto.usuario_id).first()
    if perfil is None:
        raise conflicto
    membresia = _alta_repetida(actor, perfil, rol, persona, {})
    membresia.clave_temporal = CUENTA_ACTIVA
    logger.info(
        "Alta de fijo repetida con la cuenta ya activa. cuenta=%s membresia=%s", perfil.usuario_id, membresia.pk
    )
    return membresia


def _membresia_activa(usuario_id, institucion_id, rol):
    return MembresiaInstitucion.objects.filter(
        usuario_id=usuario_id, institucion_id=institucion_id, rol=rol, estado=Estado.ACTIVA
    )


def _jornada_en_tabla(jornada: dict) -> dict:
    datos = {campo: jornada.get(campo) for campo in ("puerta_id", "hora_inicio", "hora_fin")}
    datos["dias_semana"] = ",".join(str(dia) for dia in sorted(jornada.get("dias_semana") or []))
    return datos


def _borrar_foto(clave: str) -> None:
    try:
        almacenes.almacen().eliminar(clave)
    except ServicioNoDisponible:
        # Queda un objeto cifrado sin dueño; no expone nada sin la llave Fernet.
        logger.error("Foto sin borrar tras un alta fallida: %s", clave)
