"""Registro de cuidadores fijos y temporales (BE-2.4).

El plantel sale de `actor.institucion_id`, que viene del JWT. La autorización para retirar a
un estudiante, con su cupo, estados y firma, está en `autorizaciones.py`.
"""
import logging
import uuid
from contextlib import contextmanager
from typing import Protocol

from django.db import IntegrityError, transaction

from cuidadores.fotos import cifrar_png
from cuidadores.models import Cuidador

logger = logging.getLogger(__name__)


class PermisoDenegado(Exception):
    """El actor no puede realizar la operación."""


class ReautenticacionRequerida(PermisoDenegado):
    """Falta `step_up: true` en el token."""


class Almacen(Protocol):
    """Almacenamiento de objetos cifrados. MinIO se conecta con BE-5.2."""

    def guardar(self, key: str, data: bytes) -> None: ...

    def eliminar(self, key: str) -> None: ...


@transaction.atomic
def registrar_fijo(actor, *, cedula: str, nombres: str, apellidos: str, foto, almacen: Almacen) -> Cuidador:
    """Registra al fijo, sin cuenta ni perfil: se crean cuando el colegio lo aprueba.

    Si otro padre ya registró a esa persona en el plantel, devuelve la misma fila sin cambiar
    sus datos ni su foto: así un padre no puede alterar a un cuidador que usa otro.
    """
    cuidador = _preparar(actor, Cuidador.Tipo.FIJO, cedula, nombres, apellidos)
    cifrada = cifrar_png(foto)
    fijos = Cuidador.objects.filter(
        institucion_id=cuidador.institucion_id, cedula=cuidador.cedula, tipo=Cuidador.Tipo.FIJO, es_titular=False
    )
    existente = fijos.select_for_update().first()
    if existente is None:
        try:
            _guardar_con_foto(cuidador, cifrada, almacen)
            return cuidador
        except IntegrityError:
            # Otra petición registró a la misma persona después de la consulta anterior.
            return fijos.get()
    if not existente.foto_documento_key:
        # La foto anterior se borró al terminar todas sus autorizaciones.
        _guardar_con_foto(existente, cifrada, almacen)
    return existente


@transaction.atomic
def registrar_temporal(actor, *, cedula: str, nombres: str, apellidos: str, foto, almacen: Almacen) -> Cuidador:
    """Registra al temporal. Cada registro es una fila nueva: no tiene cuenta que reutilizar."""
    cuidador = _preparar(actor, Cuidador.Tipo.TEMPORAL, cedula, nombres, apellidos)
    _guardar_con_foto(cuidador, cifrar_png(foto), almacen)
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
    return Cuidador.objects.get_or_create(
        institucion_id=institucion_id,
        perfil_id=perfil_id,
        es_titular=True,
        defaults={"tipo": titular.tipo, "cedula": cedula, "nombres": nombres, "apellidos": apellidos},
    )[0]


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
