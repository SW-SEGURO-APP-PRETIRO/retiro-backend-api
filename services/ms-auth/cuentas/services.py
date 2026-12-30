"""Ingreso, sesiones, bloqueo, clave temporal, enrolamiento y recuperación (BE-1.2 y BE-1.3)."""
import hashlib
import secrets
from collections.abc import Callable
from datetime import timedelta
from functools import lru_cache

from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from cuentas import correo as correos
from cuentas import almacen, avisos, identidades, instituciones, sesiones, tickets, tokens, totp
from cuentas.almacen import sin_redis_es_503
from cuentas.auditoria import anotar
from cuentas.errores import (
    AutenticacionFallida,
    CodigoTotpInvalido,
    ContrasenaActualInvalida,
    CuentaNoEncontrada,
    PoliticaContrasena,
    ReautenticacionFallida,
    SesionInvalida,
    TicketInvalido,
    TokenInvalido,
)
from cuentas.models import TokenRecuperacion, Usuario, normalizar_correo
from shared import marcas_pase
from shared.contrasenas import validar_contrasena

MAX_INTENTOS = 3
BLOQUEO = timedelta(minutes=15)
VIDA_RECUPERACION = timedelta(minutes=15)
# Evita llenar de correos a una persona pidiendo su recuperación una y otra vez.
MAX_RECUPERACIONES = 3
ACTIVA = Usuario.Estado.ACTIVA


@sensitive_variables("contrasena", "codigo_totp")
def ingresar(*, correo: str, contrasena: str, codigo_totp: str = "") -> dict:
    """Devuelve los tokens o un ticket. Cualquier fallo responde igual, sin decir la causa."""
    datos = _comprobar_credenciales(correo, contrasena, codigo_totp)
    if datos is None:
        raise AutenticacionFallida
    return datos


def _entregar(usuario: Usuario) -> dict | None:
    if _exige_totp(usuario):
        contexto = _contexto(usuario)
        return tokens.emitir_sesion(usuario.pk, contexto) if contexto else None
    tipo = tickets.CAMBIO if usuario.contrasena_temporal else tickets.ENROLAMIENTO
    return {
        "requiere_cambio_contrasena": usuario.contrasena_temporal,
        "requiere_enrolamiento": True,
        "ticket": tickets.emitir(tipo, usuario),
    }


@sensitive_variables("contrasena", "codigo_totp")
def _comprobar_credenciales(correo: str, contrasena: str, codigo_totp: str) -> dict | None:
    """La fila queda bloqueada: intentos simultáneos cuentan todos y un código sirve una vez.

    Un fallo devuelve `None` en vez de lanzar un error, que desharía el contador. En cambio, si
    `ms-identidades` o Redis no responden, el error deshace todo y el código sirve al reintentar.
    """
    correo = normalizar_correo(correo)
    # Siempre se calcula un hash: si no, la respuesta rápida delataría un correo inexistente. Y se
    # calcula antes de bloquear la fila: es lo más lento, y haciendo cola con la fila bloqueada varios
    # intentos a la vez tardarían más solo cuando la cuenta existe.
    comprobado = Usuario.objects.filter(correo=correo).values_list("password_hash", flat=True).first()
    comprobado = comprobado or _hash_ficticio()
    clave_ok = check_password(contrasena, comprobado)
    with transaction.atomic():
        usuario = Usuario.objects.select_for_update().filter(correo=correo).first()
        if usuario is None:
            anotar("auth.login", None, fallo=True, motivo="cuenta_inexistente")
            return None
        if usuario.password_hash != comprobado:
            # La clave cambió entre las dos lecturas: vale la de ahora.
            clave_ok = check_password(contrasena, usuario.password_hash)
        ahora = timezone.now()
        if usuario.bloqueado_hasta and usuario.bloqueado_hasta > ahora:
            anotar("auth.login", usuario.pk, fallo=True, motivo="bloqueo_temporal")
            return None
        # Se comprueba el código solo con la clave correcta: uno válido no se gasta en un fallo.
        if not clave_ok or (_exige_totp(usuario) and not totp.aceptar(usuario, codigo_totp)):
            anotar("auth.totp_invalido" if clave_ok else "auth.login", usuario.pk, fallo=True, motivo="ingreso")
            _anotar_fallo(usuario, ahora, "intentos_fallidos", "bloqueado_hasta")
            return None
        vencida = usuario.contrasena_temporal and usuario.expira_temporal <= ahora
        if usuario.estado_cuenta != ACTIVA or vencida:
            motivo = "clave_temporal_vencida" if vencida else f"cuenta_{usuario.estado_cuenta.lower()}"
            anotar("auth.login", usuario.pk, fallo=True, motivo=motivo)
            return None
        usuario.intentos_fallidos = 0
        usuario.bloqueado_hasta = None
        usuario.save(update_fields=["intentos_fallidos", "bloqueado_hasta", "totp_ultimo_paso"])
        # Con la fila aún bloqueada: un bloqueo de la cuenta que llegue ahora verá estos tokens.
        datos = _entregar(usuario)
        if datos is None:
            anotar("auth.login", usuario.pk, fallo=True, motivo="sin_rol_activo")
        else:
            anotar("auth.login", usuario.pk, motivo="sesion" if "access" in datos else "falta_enrolar")
        return datos


def _exige_totp(usuario: Usuario) -> bool:
    return usuario.totp_activo and not usuario.contrasena_temporal


def _anotar_fallo(usuario: Usuario, ahora, contador: str, bloqueo: str) -> None:
    fallos = getattr(usuario, contador) + 1
    if fallos >= MAX_INTENTOS:
        fallos = 0
        setattr(usuario, bloqueo, ahora + BLOQUEO)
        anotar("auth.bloqueo", usuario.pk, motivo="ingreso" if bloqueo == "bloqueado_hasta" else "reautenticacion")
    setattr(usuario, contador, fallos)
    usuario.save(update_fields=[contador, bloqueo])


@lru_cache(maxsize=1)
def _hash_ficticio() -> str:
    return make_password(secrets.token_urlsafe(32))


@sensitive_variables("refresh")
def refrescar(*, refresh: str) -> dict:
    """Access nuevo, sin `step_up`. El rol y el plantel se consultan otra vez: pudieron cambiar."""
    claims = tokens.leer(refresh, "refresh")
    with transaction.atomic():
        usuario = _con_sesion(claims)
        # Sin plantel anotado, una suspensión anterior no la habría cerrado: hay que ingresar otra vez.
        if not sesiones.tiene_plantel(usuario.pk, claims["jti"]):
            raise SesionInvalida
        contexto = _contexto_vigente(usuario)
        # Si la persona cambió de plantel, su sesión pasa a cerrarse con el nuevo.
        sesiones.anotar(usuario.pk, claims["jti"], claims["jti"], claims["exp"], contexto.institucion_id)
        return tokens.emitir_access(usuario.pk, contexto, sesion=claims["jti"])


@sensitive_variables("refresh")
def cerrar_sesion(access: dict, *, refresh: str) -> None:
    """Revoca el refresh y todos los access que salieron de él, también uno con `step_up`."""
    claims = tokens.leer(refresh, "refresh")
    if claims["sub"] != access["sub"]:
        raise SesionInvalida
    with transaction.atomic():
        usuario = _con_sesion(access, claims)
        de_la_sesion = sesiones.vigentes(usuario.pk, claims["jti"])
        sesiones.revocar(usuario.pk, de_la_sesion | {c["jti"]: c["exp"] for c in (access, claims)})
        anotar("auth.cierre_sesion", usuario.pk)


@sensitive_variables("contrasena", "codigo_totp")
def reautenticar(access: dict, *, contrasena: str, codigo_totp: str) -> dict:
    """Access con `step_up` por 5 minutos. Sus fallos se cuentan aparte de los del ingreso."""
    datos = None
    with transaction.atomic():
        usuario = _con_sesion(access)
        clave_ok = check_password(contrasena, usuario.password_hash)
        ahora = timezone.now()
        hasta = usuario.reautenticacion_bloqueada_hasta
        if hasta and hasta > ahora:
            anotar("auth.reautenticacion", usuario.pk, fallo=True, motivo="bloqueo_temporal")
        elif clave_ok and totp.aceptar(usuario, codigo_totp):
            usuario.reautenticaciones_fallidas = 0
            usuario.reautenticacion_bloqueada_hasta = None
            usuario.save(
                update_fields=["reautenticaciones_fallidas", "reautenticacion_bloqueada_hasta", "totp_ultimo_paso"]
            )
            sesion = sesiones.de_token(usuario.pk, access["jti"])
            datos = tokens.emitir_access(usuario.pk, _contexto_vigente(usuario), sesion=sesion, step_up=True)
            anotar("auth.reautenticacion", usuario.pk)
        else:
            tipo = "auth.totp_invalido" if clave_ok else "auth.reautenticacion"
            anotar(tipo, usuario.pk, fallo=True, motivo="reautenticacion")
            _anotar_fallo(usuario, ahora, "reautenticaciones_fallidas", "reautenticacion_bloqueada_hasta")
    # Fuera de la transacción: dentro, el error desharía el contador.
    if datos is None:
        raise ReautenticacionFallida
    return datos


def bloquear_cuenta(usuario_id: int, *, actor_id: int, comprobar: Callable[[], object] | None = None) -> None:
    """Corta el acceso de una cuenta y deja `cuenta.bloqueada` para que `ms-retiros` anule sus pases.

    El aviso se guarda en la misma transacción que el bloqueo. Al confirmarse se cortan los tokens
    y se escribe la marca de los pases, y solo después se intenta enviar esa fila. Si RabbitMQ no
    responde, la cuenta queda bloqueada igual y `enviar_avisos` lo reintenta. Si Redis no responde,
    se responde 503: pueden quedar tokens sin revocar, y repetir la llamada cierra lo que faltó.
    `comprobar` corre dentro de la transacción, antes del cambio: si lanza un error, no se bloquea nada.
    """
    with transaction.atomic():
        if comprobar:
            comprobar()
        usuario = Usuario.objects.select_for_update().filter(pk=usuario_id).first()
        if usuario is None:
            raise CuentaNoEncontrada
        # Repetir el bloqueo no pierde el estado que hay que devolver.
        if usuario.estado_cuenta != Usuario.Estado.BLOQUEADA:
            usuario.estado_previo = usuario.estado_cuenta
            usuario.estado_cuenta = Usuario.Estado.BLOQUEADA
            usuario.save(update_fields=["estado_cuenta", "estado_previo"])
        anotar("cuenta.bloqueada", usuario.pk, actor_id=actor_id)
        ocurrido = timezone.localtime()
        aviso_id = avisos.encolar(
            {
                "tipo": "cuenta.bloqueada",
                "ocurrido_en": ocurrido.isoformat(),
                # La cuenta es global: el bloqueo no es de un plantel.
                "institucion_id": None,
                "actor_id": actor_id,
                "usuario_id": usuario_id,
            }
        )

    def cerrar_acceso_y_avisar() -> None:
        # Primero los tokens y la marca. RabbitMQ puede tardar, y el access sigue valiendo 15 minutos
        # hasta que el jti queda revocado.
        try:
            sesiones.revocar(usuario_id, sesiones.vigentes(usuario_id))
            with sin_redis_es_503():
                marcas_pase.anotar_cuenta(almacen.cliente, usuario_id, None, ocurrido)
        finally:
            avisos._enviar_tras_el_bloqueo([aviso_id])

    # Dentro de otra transacción se espera a que esa confirme: si se deshace, no se cierra nada.
    # Si no hay otra, el bloqueo ya quedó guardado.
    if transaction.get_connection().in_atomic_block:
        transaction.on_commit(cerrar_acceso_y_avisar)
    else:
        cerrar_acceso_y_avisar()


def _con_sesion(*tokens_leidos: dict) -> Usuario:
    """Bloquea la cuenta y comprueba que siga activa y que ninguno de esos tokens esté revocado."""
    usuario = Usuario.objects.select_for_update().filter(pk=tokens_leidos[0]["sub"], estado_cuenta=ACTIVA).first()
    if usuario is None or any(sesiones.revocada(claims["jti"]) for claims in tokens_leidos):
        raise SesionInvalida
    return usuario


@sensitive_variables("contrasena_actual", "nueva_contrasena", "secreto")
def cambiar_contrasena_temporal(*, ticket: str, contrasena_actual: str, nueva_contrasena: str) -> dict:
    leido = tickets.leer(tickets.CAMBIO, ticket)
    with transaction.atomic():
        usuario = _bloquear(leido)
        if not usuario.contrasena_temporal or usuario.expira_temporal <= timezone.now():
            raise TicketInvalido
        if not check_password(contrasena_actual, usuario.password_hash):
            raise ContrasenaActualInvalida
        if nueva_contrasena == contrasena_actual:
            raise PoliticaContrasena
        _guardar_contrasena(usuario, nueva_contrasena)
        # Se consume al final: un error anterior no gasta el ticket.
        tickets.consumir(tickets.CAMBIO, ticket)
        secreto = totp.nuevo_secreto(usuario)
        usuario.save()
        anotar("auth.cambio_contrasena", usuario.pk, motivo="clave_temporal")
    return _enrolado(usuario, secreto)


@sensitive_variables("secreto")
def enrolar_totp(*, ticket: str) -> dict:
    leido = tickets.consumir(tickets.ENROLAMIENTO, ticket)
    with transaction.atomic():
        usuario = _bloquear(leido)
        if usuario.totp_activo or usuario.contrasena_temporal:
            raise TicketInvalido
        secreto = totp.nuevo_secreto(usuario)
        usuario.save()
    return _enrolado(usuario, secreto)


def _enrolado(usuario: Usuario, secreto: str) -> dict:
    return {"secreto_totp": secreto, "ticket_confirmacion": tickets.emitir(tickets.CONFIRMACION, usuario)}


def confirmar_enrolamiento(*, ticket: str, codigo_totp: str) -> None:
    leido = tickets.leer(tickets.CONFIRMACION, ticket)
    with transaction.atomic():
        usuario = _bloquear(leido)
        if usuario.totp_activo:
            raise TicketInvalido
        if not totp.aceptar(usuario, codigo_totp):
            raise CodigoTotpInvalido
        tickets.consumir(tickets.CONFIRMACION, ticket)
        usuario.totp_activo = True
        usuario.save(update_fields=["totp_activo", "totp_ultimo_paso"])
        anotar("auth.enrolamiento", usuario.pk)


def solicitar_recuperacion(*, correo: str) -> None:
    """No devuelve nada: quien llama no puede saber si la cuenta existe."""
    correos.en_segundo_plano(_enviar_recuperacion, normalizar_correo(correo))


def _enviar_recuperacion(correo: str) -> None:
    token = secrets.token_urlsafe(32)
    ahora = timezone.now()
    with transaction.atomic():
        usuario = Usuario.objects.select_for_update().filter(correo=correo, estado_cuenta=ACTIVA).first()
        if usuario is None:
            anotar("auth.recuperacion", None, fallo=True, motivo="sin_cuenta_activa")
            return
        if usuario.tokens_recuperacion.filter(creado_en__gt=ahora - VIDA_RECUPERACION).count() >= MAX_RECUPERACIONES:
            anotar("auth.recuperacion", usuario.pk, fallo=True, motivo="demasiadas_solicitudes")
            return
        # Solo vale el último enlace enviado.
        usuario.tokens_recuperacion.filter(usado_en__isnull=True).update(usado_en=ahora)
        usuario.tokens_recuperacion.create(
            hash_token=_sha256(token), creado_en=ahora, expira_en=ahora + VIDA_RECUPERACION
        )
    correos.enviar_recuperacion(usuario.correo, token)
    anotar("auth.recuperacion", usuario.pk, motivo="enlace_enviado")


@sensitive_variables("token", "nueva_contrasena")
def confirmar_recuperacion(*, token: str, nueva_contrasena: str) -> None:
    """Cambia la clave, cierra todas las sesiones y anula los tickets (ver `cuentas/tickets.py`).

    No toca el TOTP, que el ingreso sigue exigiendo, ni el contador de fallos y su bloqueo: si los
    borrara, quien controle el correo tendría más intentos para adivinar el código TOTP.
    """
    with transaction.atomic():
        fila = TokenRecuperacion.objects.filter(hash_token=_sha256(token)).first()
        # Se bloquea la cuenta y se vuelve a leer: dos usos simultáneos pasan de uno en uno.
        usuario = fila and Usuario.objects.select_for_update().filter(pk=fila.usuario_id, estado_cuenta=ACTIVA).first()
        ahora = timezone.now()
        if not usuario or not usuario.tokens_recuperacion.filter(
            pk=fila.pk, usado_en__isnull=True, expira_en__gt=ahora
        ).exists():
            raise TokenInvalido
        _guardar_contrasena(usuario, nueva_contrasena)
        usuario.save()
        usuario.tokens_recuperacion.filter(usado_en__isnull=True).update(usado_en=ahora)
        # Quien pidió el cambio puede haber perdido la cuenta: lo que estaba abierto se cierra.
        sesiones.revocar(usuario.pk, sesiones.vigentes(usuario.pk))
        anotar("auth.recuperacion", usuario.pk, motivo="clave_reemplazada")


def _bloquear(leido: tickets.Leido) -> Usuario:
    """Bloquea la cuenta del ticket. No sirve si la clave cambió después de emitirlo."""
    usuario = Usuario.objects.select_for_update().filter(pk=leido.usuario_id, estado_cuenta=ACTIVA).first()
    if usuario is None or tickets.huella(usuario) != leido.huella:
        raise TicketInvalido
    return usuario


@sensitive_variables("nueva")
def _guardar_contrasena(usuario: Usuario, nueva: str) -> None:
    """Aplica la política y deja la clave en la fila, sin guardarla todavía."""
    contexto = _contexto(usuario)
    plantel = contexto and contexto.institucion_id
    colegio = instituciones.nombre(plantel) if plantel else ""
    try:
        validar_contrasena(nueva, usuario.correo, colegio)
    except ValidationError as exc:
        raise PoliticaContrasena from exc
    usuario.password_hash = make_password(nueva)
    usuario.contrasena_temporal = False
    usuario.expira_temporal = None


def _contexto(usuario: Usuario) -> identidades.Contexto | None:
    return identidades.identidades().contexto(usuario.pk, es_admin_sistema=usuario.es_admin_sistema)


def _contexto_vigente(usuario: Usuario) -> identidades.Contexto:
    contexto = _contexto(usuario)
    if contexto is None:
        raise SesionInvalida
    return contexto


def _sha256(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()
