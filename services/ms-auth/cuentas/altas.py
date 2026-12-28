"""Alta de cuentas que piden otros servicios por las rutas `/internos/`.

- Postulante: primer administrador de un plantel. Ya eligió su clave; entra cuando aprueban el plantel.
- Cuenta con clave temporal: padre, guardia, cuidador fijo u otro administrador. Se crea
  `PENDIENTE` y la clave se genera y se envía recién al activarla, con el perfil ya guardado.
"""
import re
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from cuentas import correo as correos
from cuentas import identidades
from cuentas.auditoria import anotar
from cuentas.errores import Conflicto, CuentaNoEncontrada, ErrorAuth, ServicioNoDisponible
from cuentas.models import Usuario, normalizar_correo

VIDA_CLAVE_TEMPORAL = timedelta(hours=72)
# Sin caracteres que se confunden al copiarlos (0/O, 1/l/I). 16 dan más de 90 bits.
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
LARGO_CLAVE = 16
_ARGON2ID = re.compile(r"argon2\$argon2id\$v=19\$m=(\d+),t=(\d+),p=(\d+)\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+")
Estado = Usuario.Estado


@transaction.atomic
def registrar_postulante(*, institucion_id: int, correo: str, password_hash: str, persona: dict) -> int:
    if not hash_admitido(password_hash):
        raise ErrorAuth
    usuario = _crear(correo=correo, password_hash=password_hash, institucion_postulada_id=institucion_id)
    # Si falla, la transacción deshace también la cuenta.
    identidades.identidades().crear_perfil(
        usuario_id=usuario.pk, institucion_id=institucion_id, rol="ADMIN_ESCOLAR", persona=persona
    )
    anotar("cuenta.creada", usuario.pk, motivo="postulante")
    return usuario.pk


@transaction.atomic
def activar_postulante(institucion_id: int, usuario_id: int | None) -> None:
    usuario = _postulante(institucion_id, usuario_id)
    if usuario is None:
        raise CuentaNoEncontrada
    if usuario.estado_cuenta == Estado.BLOQUEADA:
        raise Conflicto
    _cambiar_estado(usuario, Estado.ACTIVA)
    anotar("cuenta.activada", usuario.pk, motivo="plantel_aprobado")


@transaction.atomic
def desactivar_postulante(institucion_id: int, usuario_id: int | None) -> None:
    """Deshace una activación. Una cuenta bloqueada sigue bloqueada."""
    usuario = _postulante(institucion_id, usuario_id)
    if usuario is None:
        raise CuentaNoEncontrada
    if usuario.estado_cuenta == Estado.ACTIVA:
        _cambiar_estado(usuario, Estado.PENDIENTE)
        anotar("cuenta.desactivada", usuario.pk, motivo="aprobacion_deshecha")
    elif usuario.estado_previo == Estado.ACTIVA:
        # Si no, al desbloquearla quedaría activa con el plantel sin aprobar.
        usuario.estado_previo = Estado.PENDIENTE
        usuario.save(update_fields=["estado_previo"])
        anotar("cuenta.desactivada", usuario.pk, motivo="aprobacion_deshecha")


@transaction.atomic
def compensar_postulante(institucion_id: int, usuario_id: int | None) -> None:
    """Borra la cuenta de una postulación fallida o rechazada. Repetirla no falla.

    Se busca por plantel y nunca por correo: si el registro falló porque el correo ya era de
    otra persona, buscarlo por correo borraría la cuenta de esa persona.
    """
    usuario = _postulante(institucion_id, usuario_id)
    if usuario is None:
        return
    if usuario.estado_cuenta != Estado.PENDIENTE:
        raise Conflicto
    identidades.identidades().eliminar_perfil(usuario.pk)
    anotar("cuenta.eliminada", usuario.pk, motivo="postulacion_deshecha")
    usuario.delete()


@transaction.atomic
def crear_cuenta(correo: str, *, es_admin_sistema: bool = False) -> int:
    """Cuenta `PENDIENTE`, sin enviar nada. Repetirla antes de activar devuelve la misma.

    Una cuenta que ya existe no cambia de tipo: pedirla como otro tipo es un conflicto. El conflicto
    lleva el `usuario_id` que ya usa ese correo, para que `ms-identidades` compruebe si es la misma
    alta repetida. Nunca lleva el de un administrador del sistema.
    """
    pendiente = Usuario.objects.filter(
        correo=normalizar_correo(correo),
        estado_cuenta=Estado.PENDIENTE,
        contrasena_temporal=True,
        es_admin_sistema=es_admin_sistema,
    ).first()
    if pendiente:
        return pendiente.pk
    # Nadie conoce esta clave: solo ocupa la columna hasta la activación.
    clave = make_password(secrets.token_urlsafe(32))
    try:
        usuario = _crear(
            correo=correo,
            password_hash=clave,
            contrasena_temporal=True,
            expira_temporal=timezone.now(),
            es_admin_sistema=es_admin_sistema,
        )
    except Conflicto as exc:
        existente = Usuario.objects.filter(correo=normalizar_correo(correo), es_admin_sistema=False).first()
        if existente is None or es_admin_sistema:
            raise
        raise Conflicto(usuario_id=existente.pk) from exc
    anotar("cuenta.creada", usuario.pk, motivo="admin_sistema" if es_admin_sistema else "clave_temporal")
    return usuario.pk


def crear_admin_sistema(correo: str, persona: dict) -> None:
    """Solo la usa el comando del servidor. Si algo falla a medias, se puede repetir."""
    usuario_id = crear_cuenta(correo, es_admin_sistema=True)
    identidades.identidades().crear_perfil(
        usuario_id=usuario_id, institucion_id=None, rol=identidades.ADMIN_SISTEMA, persona=persona
    )
    activar_cuenta(usuario_id)


@sensitive_variables("clave")
def activar_cuenta(usuario_id: int) -> None:
    """Genera la clave temporal, la envía y activa la cuenta. Si el correo falla, nada cambia.

    Repetirla no envía otra clave mientras la anterior siga vigente; si venció, envía una nueva.
    """
    with transaction.atomic():
        usuario = Usuario.objects.select_for_update().filter(pk=usuario_id).first()
        if usuario is None:
            raise CuentaNoEncontrada
        if usuario.institucion_postulada_id or usuario.estado_cuenta == Estado.BLOQUEADA:
            raise Conflicto
        ahora = timezone.now()
        vigente = not usuario.contrasena_temporal or usuario.expira_temporal > ahora
        if usuario.estado_cuenta == Estado.ACTIVA and vigente:
            return
        clave = "".join(secrets.choice(ALFABETO) for _ in range(LARGO_CLAVE))
        usuario.password_hash = make_password(clave)
        usuario.expira_temporal = ahora + VIDA_CLAVE_TEMPORAL
        usuario.estado_cuenta = Estado.ACTIVA
        usuario.save()
        try:
            correos.enviar_clave_temporal(usuario.correo, clave)
        except Exception as exc:  # noqa: BLE001
            correos.anotar_fallo("No se pudo enviar la clave temporal", exc)
            # Sin `from exc`: el error del transporte puede citar el cuerpo, que lleva la clave.
            raise ServicioNoDisponible from None
        anotar("cuenta.activada", usuario.pk, motivo="clave_temporal_enviada")


def hash_admitido(password_hash: str) -> bool:
    """Argon2id con al menos m=19456, t=2 y p=1 (FCS_COP.1)."""
    partes = _ARGON2ID.fullmatch(password_hash)
    return bool(partes) and all(int(v) >= minimo for v, minimo in zip(partes.groups(), (19456, 2, 1)))


def _crear(**datos) -> Usuario:
    try:
        with transaction.atomic():
            return Usuario.objects.create(**datos)
    except IntegrityError as exc:
        raise Conflicto from exc


def _postulante(institucion_id: int, usuario_id: int | None) -> Usuario | None:
    usuario = Usuario.objects.select_for_update().filter(institucion_postulada_id=institucion_id).first()
    if usuario and usuario_id not in (None, usuario.pk):
        raise Conflicto
    return usuario


def _cambiar_estado(usuario: Usuario, estado: str) -> None:
    usuario.estado_cuenta = estado
    usuario.save(update_fields=["estado_cuenta"])
