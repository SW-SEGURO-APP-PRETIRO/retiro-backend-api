"""Ingreso, bloqueo, clave temporal, enrolamiento y recuperación (BE-1.2)."""
import hashlib
import secrets
from datetime import timedelta
from functools import lru_cache

from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from cuentas import correo as correos
from cuentas import identidades, instituciones, tickets, tokens, totp
from cuentas.errores import (
    AutenticacionFallida,
    CodigoTotpInvalido,
    ContrasenaActualInvalida,
    PoliticaContrasena,
    TicketInvalido,
    TokenInvalido,
)
from cuentas.models import TokenRecuperacion, Usuario, normalizar_correo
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
    usuario, contexto = _comprobar_credenciales(correo, contrasena, codigo_totp)
    if usuario is None:
        raise AutenticacionFallida
    if _exige_totp(usuario):
        if contexto is None:
            raise AutenticacionFallida
        return tokens.emitir_sesion(usuario.pk, contexto)
    tipo = tickets.CAMBIO if usuario.contrasena_temporal else tickets.ENROLAMIENTO
    return {
        "requiere_cambio_contrasena": usuario.contrasena_temporal,
        "requiere_enrolamiento": True,
        "ticket": tickets.emitir(tipo, usuario.pk),
    }


@sensitive_variables("contrasena", "codigo_totp")
def _comprobar_credenciales(
    correo: str, contrasena: str, codigo_totp: str
) -> tuple[Usuario | None, identidades.Contexto | None]:
    """La fila queda bloqueada: intentos simultáneos cuentan todos y un código sirve una vez.

    Un fallo devuelve `None` en vez de lanzar un error, que desharía el contador. En cambio, si
    `ms-identidades` no responde, el error deshace todo: el código no se gasta y sirve al reintentar.
    """
    with transaction.atomic():
        usuario = Usuario.objects.select_for_update().filter(correo=normalizar_correo(correo)).first()
        # Siempre se calcula un hash: si no, la respuesta rápida delataría un correo inexistente.
        clave_ok = check_password(contrasena, usuario.password_hash if usuario else _hash_ficticio())
        if usuario is None:
            return None, None
        ahora = timezone.now()
        if usuario.bloqueado_hasta and usuario.bloqueado_hasta > ahora:
            return None, None
        # Se comprueba el código solo con la clave correcta: uno válido no se gasta en un fallo.
        if not clave_ok or (_exige_totp(usuario) and not totp.aceptar(usuario, codigo_totp)):
            _anotar_fallo(usuario, ahora)
            return None, None
        vencida = usuario.contrasena_temporal and usuario.expira_temporal <= ahora
        if usuario.estado_cuenta != ACTIVA or vencida:
            return None, None
        usuario.intentos_fallidos = 0
        usuario.bloqueado_hasta = None
        usuario.save(update_fields=["intentos_fallidos", "bloqueado_hasta", "totp_ultimo_paso"])
        return usuario, _contexto(usuario) if _exige_totp(usuario) else None


def _exige_totp(usuario: Usuario) -> bool:
    return usuario.totp_activo and not usuario.contrasena_temporal


def _anotar_fallo(usuario: Usuario, ahora) -> None:
    usuario.intentos_fallidos += 1
    if usuario.intentos_fallidos >= MAX_INTENTOS:
        usuario.intentos_fallidos = 0
        usuario.bloqueado_hasta = ahora + BLOQUEO
    usuario.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])


@lru_cache(maxsize=1)
def _hash_ficticio() -> str:
    return make_password(secrets.token_urlsafe(32))


@sensitive_variables("contrasena_actual", "nueva_contrasena", "secreto")
def cambiar_contrasena_temporal(*, ticket: str, contrasena_actual: str, nueva_contrasena: str) -> dict:
    usuario_id = tickets.leer(tickets.CAMBIO, ticket)
    with transaction.atomic():
        usuario = _bloquear(usuario_id)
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
    return _enrolado(usuario, secreto)


@sensitive_variables("secreto")
def enrolar_totp(*, ticket: str) -> dict:
    usuario_id = tickets.consumir(tickets.ENROLAMIENTO, ticket)
    with transaction.atomic():
        usuario = _bloquear(usuario_id)
        if usuario.totp_activo or usuario.contrasena_temporal:
            raise TicketInvalido
        secreto = totp.nuevo_secreto(usuario)
        usuario.save()
    return _enrolado(usuario, secreto)


def _enrolado(usuario: Usuario, secreto: str) -> dict:
    return {"secreto_totp": secreto, "ticket_confirmacion": tickets.emitir(tickets.CONFIRMACION, usuario.pk)}


def confirmar_enrolamiento(*, ticket: str, codigo_totp: str) -> None:
    usuario_id = tickets.leer(tickets.CONFIRMACION, ticket)
    with transaction.atomic():
        usuario = _bloquear(usuario_id)
        if usuario.totp_activo:
            raise TicketInvalido
        if not totp.aceptar(usuario, codigo_totp):
            raise CodigoTotpInvalido
        tickets.consumir(tickets.CONFIRMACION, ticket)
        usuario.totp_activo = True
        usuario.save(update_fields=["totp_activo", "totp_ultimo_paso"])


def solicitar_recuperacion(*, correo: str) -> None:
    """No devuelve nada: quien llama no puede saber si la cuenta existe."""
    correos.en_segundo_plano(_enviar_recuperacion, normalizar_correo(correo))


def _enviar_recuperacion(correo: str) -> None:
    token = secrets.token_urlsafe(32)
    ahora = timezone.now()
    with transaction.atomic():
        usuario = Usuario.objects.select_for_update().filter(correo=correo, estado_cuenta=ACTIVA).first()
        if usuario is None:
            return
        if usuario.tokens_recuperacion.filter(creado_en__gt=ahora - VIDA_RECUPERACION).count() >= MAX_RECUPERACIONES:
            return
        # Solo vale el último enlace enviado.
        usuario.tokens_recuperacion.filter(usado_en__isnull=True).update(usado_en=ahora)
        usuario.tokens_recuperacion.create(
            hash_token=_sha256(token), creado_en=ahora, expira_en=ahora + VIDA_RECUPERACION
        )
    correos.enviar_recuperacion(usuario.correo, token)


@sensitive_variables("token", "nueva_contrasena")
def confirmar_recuperacion(*, token: str, nueva_contrasena: str) -> None:
    """Cambia la clave. No toca el TOTP: el ingreso siguiente lo sigue exigiendo."""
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
        usuario.intentos_fallidos = 0
        usuario.bloqueado_hasta = None
        usuario.save()
        usuario.tokens_recuperacion.filter(usado_en__isnull=True).update(usado_en=ahora)


def _bloquear(usuario_id: int) -> Usuario:
    usuario = Usuario.objects.select_for_update().filter(pk=usuario_id, estado_cuenta=ACTIVA).first()
    if usuario is None:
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


def _sha256(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()
