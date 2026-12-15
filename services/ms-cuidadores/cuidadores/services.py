"""Registro de cuidadores fijos y temporales (BE-2.4).

El plantel sale de `actor.institucion_id`, que viene del JWT. La autorización para retirar a
un estudiante, con su cupo, estados y firma, está en `autorizaciones.py`.
"""
import logging
import uuid
from contextlib import contextmanager
from typing import Protocol

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import IntegrityError, transaction

from cuidadores.fotos import cifrar_png
from cuidadores.models import CorreoPendiente, Cuidador

logger = logging.getLogger(__name__)


class PermisoDenegado(Exception):
    """El actor no puede realizar la operación."""


class ReautenticacionRequerida(PermisoDenegado):
    """Falta `step_up: true` en el token."""


class CuentaNoCreada(Exception):
    """No se puede crear la cuenta del fijo: falta su correo o la respuesta no es coherente."""


class Almacen(Protocol):
    """Almacenamiento de objetos cifrados. MinIO se conecta con BE-5.2."""

    def guardar(self, key: str, data: bytes) -> None: ...

    def eliminar(self, key: str) -> None: ...


class Cuentas(Protocol):
    """Alta de la cuenta del fijo en `ms-auth` y `ms-identidades`, que se conectan después.

    Debe crear el `Usuario` con una clave temporal de cambio obligatorio, el `PerfilPersona` y
    la membresía `CUIDADOR_FIJO`, y enviar la clave al correo. Devuelve el `perfil_id`. Repetir
    la llamada con la misma cédula y el mismo plantel devuelve el mismo perfil sin otra cuenta.
    """

    def crear_cuenta_fijo(
        self, *, institucion_id: int, cedula: str, nombres: str, apellidos: str, correo: str
    ) -> int: ...


@transaction.atomic
def registrar_fijo(
    actor, *, cedula: str, nombres: str, apellidos: str, correo: str, foto, almacen: Almacen
) -> Cuidador:
    """Registra al fijo, sin cuenta ni perfil: se crean cuando el colegio lo aprueba.

    Guarda el correo cifrado en `CorreoPendiente` hasta entonces. Si otro padre ya registró a
    esa persona en el plantel, devuelve la misma fila sin cambiar sus datos, su foto ni el
    correo pendiente: así un padre no puede alterar a un cuidador que usa otro.
    """
    cuidador = _preparar(actor, Cuidador.Tipo.FIJO, cedula, nombres, apellidos)
    correo = _validar_correo(correo)
    cifrada = cifrar_png(foto)
    fijos = Cuidador.objects.filter(
        institucion_id=cuidador.institucion_id, cedula=cuidador.cedula, tipo=Cuidador.Tipo.FIJO, es_titular=False
    )
    existente = fijos.select_for_update().first()
    if existente is None:
        try:
            _guardar_con_foto(cuidador, cifrada, almacen)
            existente = cuidador
        except IntegrityError:
            # Otra petición registró a la misma persona después de la consulta anterior.
            existente = fijos.get()
    elif not existente.foto_documento_key:
        # La foto anterior se borró al terminar todas sus autorizaciones.
        _guardar_con_foto(existente, cifrada, almacen)
    if existente.perfil_id is None:
        _guardar_correo(existente, correo)
    return existente


@transaction.atomic
def registrar_temporal(actor, *, cedula: str, nombres: str, apellidos: str, foto, almacen: Almacen) -> Cuidador:
    """Registra al temporal. Cada registro es una fila nueva: no tiene cuenta que reutilizar."""
    cuidador = _preparar(actor, Cuidador.Tipo.TEMPORAL, cedula, nombres, apellidos)
    _guardar_con_foto(cuidador, cifrar_png(foto), almacen)
    return cuidador


def activar_fijo(cuidador_id: int, *, cuentas: Cuentas) -> Cuidador:
    """Crea la cuenta del fijo al aprobarlo y guarda su `perfil_id`. Si ya la tiene, no hace nada.

    Se llama fuera de toda transacción que bloquee filas: la llamada a otros servicios puede
    tardar. Si falla, el correo pendiente se conserva y se puede reintentar.
    """
    cuidador = Cuidador.objects.get(pk=cuidador_id)
    if cuidador.tipo != Cuidador.Tipo.FIJO or cuidador.es_titular:
        raise CuentaNoCreada("Solo un cuidador fijo recibe una cuenta.")
    if cuidador.perfil_id is not None:
        return cuidador
    pendiente = CorreoPendiente.objects.filter(cuidador=cuidador).first()
    if pendiente is None:
        raise CuentaNoCreada("Falta el correo del cuidador fijo.")
    perfil_id = int(
        cuentas.crear_cuenta_fijo(
            institucion_id=cuidador.institucion_id,
            cedula=cuidador.cedula,
            nombres=cuidador.nombres,
            apellidos=cuidador.apellidos,
            correo=_fernet().decrypt(pendiente.correo_cifrado.encode()).decode(),
        )
    )
    with transaction.atomic():
        cuidador = Cuidador.objects.select_for_update().get(pk=cuidador_id)
        if cuidador.perfil_id is None:
            cuidador.perfil_id = perfil_id
            cuidador.save(update_fields=["perfil_id"])
        elif cuidador.perfil_id != perfil_id:
            # Dos aprobaciones a la vez recibieron perfiles distintos: `Cuentas` no fue idempotente.
            raise CuentaNoCreada("La cuenta del cuidador fijo no coincide con la ya registrada.")
        CorreoPendiente.objects.filter(cuidador=cuidador).delete()
    return cuidador


def asegurar_titular(*, institucion_id: int, perfil_id: int, cedula: str, nombres: str, apellidos: str) -> Cuidador:
    """Devuelve el cuidador que representa al propio padre y lo crea si no existe.

    No crea cuenta ni guarda foto: usa las del padre. Se llama al vincularlo con un
    estudiante, con datos de `ms-identidades` y nunca del cuerpo de una petición.
    """
    titular = Cuidador(
        institucion_id=institucion_id,
        tipo=Cuidador.Tipo.FIJO,
        perfil_id=perfil_id,
        es_titular=True,
        cedula=cedula,
        nombres=nombres,
        apellidos=apellidos,
    )
    titular.full_clean(validate_unique=False, validate_constraints=False)
    existente = _titular_existente(institucion_id, perfil_id)
    if existente is not None:
        return existente
    try:
        with transaction.atomic():
            titular.save()
    except IntegrityError:
        # Otro vínculo del mismo padre creó el pase después de la consulta anterior. Si la fila
        # no aparece, el error es otro y no se oculta.
        existente = _titular_existente(institucion_id, perfil_id)
        if existente is None:
            raise
        return existente
    return titular


def _titular_existente(institucion_id: int, perfil_id: int) -> Cuidador | None:
    return Cuidador.objects.filter(institucion_id=institucion_id, perfil_id=perfil_id, es_titular=True).first()


def exigir(actor, *roles: str) -> None:
    """Exige uno de los roles, un plantel en el token y `step_up`."""
    if actor.rol not in roles or not actor.institucion_id:
        raise PermisoDenegado("Su rol no permite esta operación.")
    if actor.step_up is not True:
        raise ReautenticacionRequerida("La operación exige reautenticación.")


def _preparar(actor, tipo: str, cedula: str, nombres: str, apellidos: str) -> Cuidador:
    exigir(actor, "PADRE")
    cuidador = Cuidador(
        institucion_id=actor.institucion_id,
        tipo=tipo,
        cedula=cedula.strip(),
        nombres=nombres.strip(),
        apellidos=apellidos.strip(),
    )
    cuidador.full_clean(validate_unique=False, validate_constraints=False)
    return cuidador


def _validar_correo(correo: str) -> str:
    correo = (correo or "").strip()
    try:
        EmailValidator()(correo)
    except ValidationError as exc:
        raise ValidationError({"correo": "Correo inválido."}) from exc
    if len(correo) > 254:
        raise ValidationError({"correo": "El correo supera los 254 caracteres."})
    return correo


def _guardar_correo(cuidador: Cuidador, correo: str) -> None:
    """Conserva el primer correo recibido: otro padre no puede cambiarlo."""
    if not CorreoPendiente.objects.filter(cuidador=cuidador).exists():
        try:
            with transaction.atomic():
                CorreoPendiente.objects.create(
                    cuidador=cuidador, correo_cifrado=_fernet().encrypt(correo.encode()).decode()
                )
        except IntegrityError:
            # Otro padre lo guardó al mismo tiempo: se queda el suyo.
            if not CorreoPendiente.objects.filter(cuidador=cuidador).exists():
                raise


def _fernet() -> Fernet:
    return Fernet(settings.FERNET_KEY)


def _guardar_con_foto(cuidador: Cuidador, cifrada: bytes, almacen: Almacen) -> None:
    with _foto_guardada(cuidador.institucion_id, cifrada, almacen) as key, transaction.atomic():
        cuidador.foto_documento_key = key
        cuidador.save()


@contextmanager
def _foto_guardada(institucion_id: int, cifrada: bytes, almacen: Almacen):
    """Guarda la foto y la borra si la fila no llega a guardarse."""
    # Clave aleatoria: no revela la cédula ni el nombre.
    key = f"instituciones/{institucion_id}/cuidadores/{uuid.uuid4().hex}.fernet"
    almacen.guardar(key, cifrada)
    try:
        yield key
    except Exception:
        try:
            almacen.eliminar(key)
        except Exception:
            logger.exception("Quedó una foto sin registro: %s", key)
        raise
