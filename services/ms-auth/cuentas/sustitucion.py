"""Sustituye a un administrador escolar sin dejar el plantel en cero (BE-1.10).

Son varios pasos en dos servicios, sin una transacción común. El orden protege al plantel: el nuevo
ya puede ingresar antes de que el anterior salga. Si algo falla en medio quedan los dos, nunca
ninguno, y repetir la misma petición completa lo que faltó.

1. `ms-identidades`: el anterior es administrador activo de ese plantel. Antes de crear nada.
2. `db_auth`: la cuenta del nuevo. `ms-identidades`: su perfil, que ya lo deja como administrador.
3. Correo: su clave temporal. La cuenta queda `ACTIVA`.
4. `ms-identidades`: activa al nuevo y da de baja al anterior, todo o nada. Esa baja avisa por la cola
   `auth.revocaciones`, que cierra las sesiones del anterior (`revocaciones.py`).
"""
import logging
import uuid
from contextlib import contextmanager

import redis
from django.db import transaction
from django.utils import timezone

from cuentas import administracion, almacen, altas, identidades
from cuentas.almacen import sin_redis_es_503
from cuentas.auditoria import anotar, ip_actual
from cuentas.errores import Conflicto, CuentaNoEncontrada
from cuentas.identidades import ADMIN_ESCOLAR, Membresia
from cuentas.models import Usuario, normalizar_correo

logger = logging.getLogger(__name__)

Estado = Usuario.Estado
# Más que la suma de las esperas de todos los pasos. Si el proceso muere, el candado se suelta solo.
VIDA_CANDADO_SEGUNDOS = 120
# Borra el candado solo si sigue siendo el propio: el de otra petición no se toca.
SOLTAR = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"


def sustituir(
    access: dict, anterior_id: int, *, institucion_id: int, nuevo_usuario_id: int | None = None,
    persona: dict | None = None,
) -> dict:
    """El nuevo llega como una cuenta que ya existe o como los datos de una `persona`."""
    actor_id = int(access["sub"])
    if not Usuario.objects.filter(pk=anterior_id).exists():
        raise CuentaNoEncontrada
    try:
        with _candado(institucion_id):
            nuevo_id = _sustituir(access, anterior_id, institucion_id, nuevo_usuario_id, persona)
    except Conflicto as exc:
        motivo = exc.detalles.get("motivo", "conflicto")
        anotar("cuenta.sustituida", anterior_id, fallo=True, motivo=motivo, actor_id=actor_id)
        raise
    anotar("cuenta.sustituida", anterior_id, actor_id=actor_id)
    return {"institucion_id": institucion_id, "anterior_usuario_id": anterior_id, "nuevo_usuario_id": nuevo_id}


def _sustituir(
    access: dict, anterior_id: int, institucion_id: int, nuevo_id: int | None, persona: dict | None
) -> int:
    _exigir_plantel_aprobado(institucion_id)
    if persona:
        nuevo_id = Usuario.objects.filter(correo=normalizar_correo(persona["correo"])).values_list("pk", flat=True).first()
    elif not Usuario.objects.filter(pk=nuevo_id).exists():
        raise CuentaNoEncontrada
    _exigir_cuenta_util(nuevo_id, anterior_id)

    hecha = _ya_hecha(anterior_id, nuevo_id, institucion_id)
    if persona:
        nuevo_id = _registrar(persona, institucion_id)
    else:
        _exigir_rol_libre(nuevo_id, institucion_id)
    _asegurar_ingreso(nuevo_id, puede_activar=bool(persona))
    if not hecha:
        _cambiar(access, anterior_id, nuevo_id, institucion_id)
    return nuevo_id


@contextmanager
def _candado(institucion_id: int):
    """Una sustitución a la vez por plantel: si no, la que pierde dejaría un administrador de más."""
    clave, propio = f"sustitucion:{institucion_id}", str(uuid.uuid4())
    with sin_redis_es_503():
        libre = almacen.cliente.set(clave, propio, nx=True, ex=VIDA_CANDADO_SEGUNDOS)
    if not libre:
        raise Conflicto(motivo="sustitucion_en_curso")
    try:
        yield
    finally:
        try:
            almacen.cliente.eval(SOLTAR, 1, clave, propio)
        except redis.RedisError as exc:
            # El resultado no cambia: el candado vence solo.
            logger.warning("No se soltó el candado del plantel %s: %s", institucion_id, type(exc).__name__)


def _exigir_plantel_aprobado(institucion_id: int) -> None:
    """Sin esto, el nuevo entraría a un plantel que nadie aprobó: su cuenta se activa aquí mismo."""
    postulante = Usuario.objects.filter(institucion_postulada_id=institucion_id).first()
    if postulante and Estado.ACTIVA not in (postulante.estado_cuenta, postulante.estado_previo):
        raise Conflicto(motivo="plantel_sin_aprobar")


def _exigir_cuenta_util(nuevo_id: int | None, anterior_id: int) -> None:
    """Se comprueba antes de tocar `ms-identidades`: una cuenta bloqueada no debe recibir el rol."""
    if nuevo_id is None:
        return
    if nuevo_id == anterior_id:
        raise Conflicto(motivo="misma_cuenta")
    nuevo = Usuario.objects.get(pk=nuevo_id)
    if nuevo.es_admin_sistema:
        raise Conflicto(motivo="cuenta_con_otro_rol")
    if nuevo.estado_cuenta == Estado.BLOQUEADA:
        raise Conflicto(motivo="cuenta_nueva_bloqueada")


def _membresias(*cuentas: int | None) -> list[Membresia]:
    ids = [cuenta for cuenta in cuentas if cuenta is not None]
    return identidades.identidades().membresias(usuario_ids=ids, solo_activas=False)


def _ya_hecha(anterior_id: int, nuevo_id: int | None, institucion_id: int) -> bool:
    """`True` si una petición anterior terminó y se perdió su respuesta.

    `ms-identidades` responde 409 al repetirla, igual que en un conflicto real. Se distinguen por cómo
    quedaron las dos cuentas: el anterior de baja y el nuevo activo es justo lo que se pide.
    """
    activa = {
        m.usuario_id: m.activa
        for m in _membresias(anterior_id, nuevo_id)
        if (m.rol, m.institucion_id) == (ADMIN_ESCOLAR, institucion_id)
    }
    if activa.get(anterior_id):
        return False
    if anterior_id in activa and activa.get(nuevo_id):
        return True
    raise Conflicto(motivo="anterior_no_es_administrador")


def _registrar(persona: dict, institucion_id: int) -> int:
    """Cuenta y perfil del nuevo. Repetirla con los mismos datos devuelve la misma cuenta.

    Si la cédula choca, la cuenta queda `PENDIENTE`, sin clave ni rol, y se usa al corregir los datos.
    No se borra: si solo se perdió la respuesta, su perfil quedaría sin cuenta y la cédula ocupada.
    """
    datos = {campo: persona[campo] for campo in ("cedula", "nombres", "apellidos", "telefono")}
    try:
        nuevo_id = altas.crear_cuenta(persona["correo"])
    except Conflicto as exc:
        # El correo ya tiene cuenta. `crear_perfil` solo la acepta con esa cédula, ese plantel y ese rol.
        nuevo_id = exc.detalles.get("usuario_id")
        if nuevo_id is None:
            raise Conflicto(motivo="cuenta_con_otro_rol") from exc
    try:
        identidades.identidades().crear_perfil(
            usuario_id=nuevo_id, institucion_id=institucion_id, rol=ADMIN_ESCOLAR, persona=datos
        )
    except Conflicto as exc:
        raise Conflicto(motivo="persona_en_conflicto") from exc
    return nuevo_id


def _exigir_rol_libre(nuevo_id: int, institucion_id: int) -> None:
    """La misma regla de `ms-identidades`, antes de enviarle a nadie una clave."""
    suyas = _membresias(nuevo_id)
    otras = [m for m in suyas if m.activa and (m.rol, m.institucion_id) != (ADMIN_ESCOLAR, institucion_id)]
    if otras or not suyas:
        raise Conflicto(motivo="cuenta_con_otro_rol")


def _asegurar_ingreso(nuevo_id: int, *, puede_activar: bool) -> None:
    """El nuevo queda `ACTIVA` y con una clave que sirve. Si el correo falla, el anterior no sale."""
    nuevo = Usuario.objects.get(pk=nuevo_id)
    if nuevo.estado_cuenta == Estado.PENDIENTE and not puede_activar:
        raise Conflicto(motivo="cuenta_nueva_pendiente")
    vencida = nuevo.contrasena_temporal and nuevo.expira_temporal <= timezone.now()
    if nuevo.estado_cuenta != Estado.ACTIVA or vencida:
        altas.activar_cuenta(nuevo_id)


def _cambiar(access: dict, anterior_id: int, nuevo_id: int, institucion_id: int) -> None:
    with transaction.atomic():
        # Con las filas bloqueadas, nadie bloquea al nuevo ni a quien actúa hasta terminar el cambio.
        nuevo = administracion.bloquear_filas(access, nuevo_id).get(nuevo_id)
        if nuevo is None or nuevo.estado_cuenta != Estado.ACTIVA:
            raise Conflicto(motivo="cuenta_nueva_bloqueada")
        try:
            identidades.identidades().sustituir_administrador(
                institucion_id=institucion_id,
                anterior_usuario_id=anterior_id,
                nuevo_usuario_id=nuevo_id,
                actor_id=int(access["sub"]),
                ip_origen=ip_actual(),
            )
        except Conflicto as exc:
            # Otra petición pudo completar el mismo cambio. Si no fue eso, lanza el conflicto real.
            if not _ya_hecha(anterior_id, nuevo_id, institucion_id):
                raise Conflicto(motivo="cuenta_con_otro_rol") from exc
