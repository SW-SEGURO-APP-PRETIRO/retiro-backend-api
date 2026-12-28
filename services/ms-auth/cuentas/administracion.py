"""Consulta, bloqueo y desbloqueo de cuentas por un `ADMIN_SISTEMA` (BE-1.10).

El rol y el plantel de cada cuenta viven en `ms-identidades`: para filtrar por ellos se le piden los ids.
La sustitución de un administrador escolar está en `sustitucion.py`.
"""
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from cuentas import identidades, services, sesiones
from cuentas.auditoria import anotar
from cuentas.errores import (
    Conflicto,
    CuentaNoEncontrada,
    PermisoDenegado,
    ReautenticacionRequerida,
    SesionInvalida,
)
from cuentas.models import Usuario

Estado = Usuario.Estado
POR_PAGINA = 20
# SQL Server admite 2100 parámetros por consulta.
LOTE_IDS = 1_000


def autorizar(access: dict, *, step_up: bool) -> None:
    """La firma no basta: la sesión sigue abierta y la cuenta sigue activa y es `ADMIN_SISTEMA`."""
    _exigir_admin(access, Usuario.objects.filter(pk=access["sub"]).first())
    if step_up and access["step_up"] is not True:
        anotar("auth.permiso_denegado", int(access["sub"]), fallo=True, motivo="sin_step_up")
        raise ReautenticacionRequerida


def listar(
    *, estado: str | None = None, rol: str | None = None, institucion_id: int | None = None, pagina: int = 1
) -> dict:
    """El rol y el plantel son los vigentes: una membresía inactiva no cuenta.

    Primero se cruzan todos los ids con el estado de la cuenta y después se divide en páginas. Al
    revés, los totales serían los de `ms-identidades` y habría páginas con menos cuentas o vacías.
    """
    cuentas = Usuario.objects.order_by("pk")
    if estado:
        cuentas = cuentas.filter(estado_cuenta=estado)
    if rol == identidades.ADMIN_SISTEMA:
        # Rol global: está en `db_auth` y no pertenece a ningún plantel.
        cuentas = cuentas.none() if institucion_id else cuentas.filter(es_admin_sistema=True)
    elif rol or institucion_id:
        cuentas = _con_membresia(cuentas, rol, institucion_id)
    paginas = Paginator(cuentas, POR_PAGINA)
    actual = paginas.get_page(pagina)
    return {
        "cuentas": [_resumen(usuario) for usuario in actual],
        "total": paginas.count,
        "pagina": actual.number,
        "paginas": paginas.num_pages,
    }


def _con_membresia(cuentas: QuerySet, rol: str | None, institucion_id: int | None) -> list[Usuario]:
    encontradas = identidades.identidades().membresias(rol=rol, institucion_id=institucion_id)
    ids = sorted({membresia.usuario_id for membresia in encontradas})
    # Para una cuenta `ADMIN_SISTEMA` manda ese rol, igual que al ingresar.
    cuentas = cuentas.filter(es_admin_sistema=False)
    return [
        usuario for i in range(0, len(ids), LOTE_IDS) for usuario in cuentas.filter(pk__in=ids[i:i + LOTE_IDS])
    ]


def bloquear(access: dict, usuario_id: int) -> None:
    actor_id = int(access["sub"])
    if usuario_id == actor_id:
        anotar("cuenta.bloqueada", usuario_id, fallo=True, motivo="cuenta_propia", actor_id=actor_id)
        raise Conflicto
    services.bloquear_cuenta(usuario_id, actor_id=actor_id, comprobar=lambda: bloquear_filas(access, usuario_id))


def desbloquear(access: dict, usuario_id: int) -> None:
    """Devuelve la cuenta al estado que tenía: una `PENDIENTE` no se activa por esta vía."""
    with transaction.atomic():
        usuario = bloquear_filas(access, usuario_id).get(usuario_id)
        if usuario is None:
            raise CuentaNoEncontrada
        if usuario.estado_cuenta != Estado.BLOQUEADA:
            raise Conflicto
        # Si Redis falló al bloquear, quedaron tokens sin revocar: no deben volver a servir.
        sesiones.revocar(usuario_id, sesiones.vigentes(usuario_id))
        usuario.estado_cuenta = usuario.estado_previo or Estado.PENDIENTE
        usuario.estado_previo = ""
        usuario.save(update_fields=["estado_cuenta", "estado_previo"])
        anotar("cuenta.desbloqueada", usuario_id, actor_id=int(access["sub"]))


def bloquear_filas(access: dict, usuario_id: int) -> dict[int, Usuario]:
    """Bloquea en la base la fila de quien actúa y la otra, y comprueba otra vez al administrador.

    Como quien actúa sigue activo y no puede bloquearse a sí mismo, siempre queda un `ADMIN_SISTEMA`:
    si dos se bloquean a la vez, el segundo ya está bloqueado cuando le toca. El orden por `pk`
    evita que cada uno espere la fila que tiene el otro.
    """
    actor_id = int(access["sub"])
    # Sin `pk__in`: con un id que no cabe en la columna daría 500 en vez de 404.
    filas = Usuario.objects.select_for_update().filter(Q(pk=actor_id) | Q(pk=usuario_id)).order_by("pk")
    por_id = {usuario.pk: usuario for usuario in filas}
    _exigir_admin(access, por_id.get(actor_id))
    return por_id


def _exigir_admin(access: dict, actor: Usuario | None) -> None:
    if actor is None or actor.estado_cuenta != Estado.ACTIVA or sesiones.revocada(access["jti"]):
        raise SesionInvalida
    if not actor.es_admin_sistema:
        anotar("auth.permiso_denegado", actor.pk, fallo=True, motivo="no_es_admin_sistema")
        raise PermisoDenegado


def _resumen(usuario: Usuario) -> dict:
    # Una cuenta PENDIENTE todavía no recibió su clave: se genera y se envía al activarla.
    enviada = usuario.contrasena_temporal and Estado.PENDIENTE not in (usuario.estado_cuenta, usuario.estado_previo)
    return {
        "usuario_id": usuario.pk,
        "correo": usuario.correo,
        "estado": usuario.estado_cuenta,
        "es_admin_sistema": usuario.es_admin_sistema,
        "creado_en": timezone.localtime(usuario.creado_en).isoformat(),
        "clave_temporal": {
            "expira_en": timezone.localtime(usuario.expira_temporal).isoformat(),
            "vencida": usuario.expira_temporal <= timezone.now(),
        } if enviada else None,
    }
