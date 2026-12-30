"""Consumo de un código en la puerta (BE-3.2): cada código sirve una vez; el del temporal, una por día.

`POST /retiros/validar/` (BE-3.4) lo llama después del rol, la jornada y la ventana de aceptación.
`reconocer` y `clasificar` no escriben: la puerta las usa para no decir «todavía no es hora» a un
código vencido o repetido, y para no consumir uno que aún no es hora.

Las consultas a otros servicios van antes de la transacción. Dentro, con la fila bloqueada, se
comprueba todo otra vez: de varios escaneos simultáneos solo uno encuentra el pase sin usar.
"""
import logging
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import redis
from django.db import transaction
from django.utils import timezone

from retiros import antirrepeticion, avisos, tokens, vigencia
from retiros.emision import PermisoDenegado
from retiros.firma import firma_valida, firmar
from retiros.models import PaseQR, SesionSalida
from retiros.puertos import Dependencias, ServicioNoDisponible, SinAcceso
from retiros.vigencia import Emisor
from shared.drf_jwt import entero_positivo

logger = logging.getLogger(__name__)

FORMATO = re.compile(r"[A-Za-z0-9_-]{43}")


class PaseRechazado(Exception):
    """El código no permite retirar. `motivo` es para el log y la bitácora, no para el guardia."""

    # Suma para las alertas de 3 y 5 en la misma puerta.
    cuenta = False
    alterado = False

    def __init__(self, mensaje: str, *, motivo: str, pase_id: int | None = None) -> None:
        super().__init__(mensaje)
        self.motivo, self.pase_id = motivo, pase_id


class PaseInvalido(PaseRechazado):
    """No existe, es de otro plantel o fue alterado. Los tres dan el mismo mensaje."""

    cuenta = True

    def __init__(self, *, motivo: str, pase_id: int | None = None, alterado: bool = False) -> None:
        super().__init__("El código no es válido.", motivo=motivo, pase_id=pase_id)
        self.alterado = alterado


class PaseConsumido(PaseRechazado):
    """Repetido: era legítimo y ya se usó; en el estático, hoy. Aunque además haya vencido."""

    cuenta = True


class PaseVencido(PaseRechazado):
    """Era legítimo, nadie lo usó y ya no sirve."""


class PuertaEquivocada(PaseRechazado):
    """El guardia no opera en esa puerta. Ni siquiera se mira el código."""


class AutorizacionNegada(PaseRechazado, PermisoDenegado):
    """El código está bien, pero hoy la autorización no permite retirar."""


def reconocer(institucion_id: int, codigo: str) -> PaseQR:
    """Localiza el pase y comprueba la firma. No audita ni escribe."""
    pase = _buscar(institucion_id, codigo)
    _exigir_firma(pase)
    return pase


def clasificar(pase: PaseQR, ahora: datetime, zona: ZoneInfo) -> str:
    """`usar`, `vencido` o `repetido`. No escribe. Una sesión ya cerrada cuenta como vencida."""
    if pase.sesion_id is not None and pase.sesion.estado != SesionSalida.Estado.VIGENTE:
        return "vencido"
    try:
        _exigir_disponible(pase, ahora, zona)
    except PaseConsumido:
        return "repetido"
    except PaseVencido:
        return "vencido"
    return "usar"


def consumir(
    guardia, codigo: str, *, puerta_id: int, puerta_asignada_id: int | None, deps: Dependencias,
    ip_origen: str | None = None,
) -> PaseQR:
    """Consume el código y devuelve su pase, o lanza el motivo por el que no se puede.

    `PaseRechazado` deja su evento en la bitácora. Con `ServicioNoDisponible` no se consumió nada.

    No llamar dentro de otra `transaction.atomic()`: si esa se deshace, la marca queda en Redis y el
    siguiente escaneo legítimo parecería una fila restaurada.
    """
    try:
        if puerta_asignada_id is None or puerta_id != puerta_asignada_id:
            raise PuertaEquivocada("Esta no es su puerta asignada.", motivo="PUERTA_EQUIVOCADA")
        pase = _consumir(guardia.institucion_id, codigo, deps)
    except PaseRechazado as rechazo:
        _registrar_rechazo(guardia, rechazo, puerta_id, ip_origen)
        raise
    logger.info(
        "Pase consumido: pase_id=%s tipo=%s institucion_id=%s puerta_id=%s guardia_perfil_id=%s",
        pase.pk, pase.tipo, pase.institucion_id, puerta_id, guardia.perfil_id,
    )
    return pase


def _consumir(institucion_id: int, codigo: str, deps: Dependencias) -> PaseQR:
    pase = _buscar(institucion_id, codigo)
    _exigir_emisor(pase)
    _exigir_firma(pase)
    try:
        zona = deps.instituciones.plantel(institucion_id).zona
    except SinAcceso as exc:
        raise AutorizacionNegada(
            "La institución no se encuentra activa.", motivo="PLANTEL_NO_ACTIVO", pase_id=pase.pk
        ) from exc
    # Primera revisión, sin bloquear: un repetido o vencido no llega a molestar a ms-cuidadores.
    ahora = timezone.now()
    try:
        _exigir_disponible(pase, ahora, zona)
    except PaseVencido:
        if pase.tipo == PaseQR.Tipo.ESTATICO and ahora < pase.expira_en:
            # Solo pasó la hora de hoy. Si su primer día aún no llega, el motivo es ese: decir
            # «vencido» haría descartar un código que mañana sirve.
            _exigir_autorizacion(pase, _dia(ahora, zona), deps)
        raise
    _exigir_cuenta(pase)
    _exigir_autorizacion(pase, _dia(ahora, zona), deps)

    with transaction.atomic():
        # Primero la sesión y después el pase, como al rotar: en otro orden se bloquearían entre sí.
        sesion = pase.sesion_id and SesionSalida.objects.select_for_update().get(pk=pase.sesion_id)
        pase = PaseQR.objects.select_for_update().get(pk=pase.pk)
        _exigir_emisor(pase)
        _exigir_firma(pase)
        ahora = timezone.now()
        dia = _dia(ahora, zona)
        vence = _exigir_disponible(pase, ahora, zona)
        _exigir_cuenta(pase)
        if antirrepeticion.esta_marcado(pase, dia):
            # La marca solo se pone después de confirmar el consumo. Si la fila dice que no se usó,
            # alguien repuso la anterior, que conserva una firma correcta.
            raise PaseInvalido(motivo="FILA_RESTAURADA", pase_id=pase.pk, alterado=True)
        if sesion and sesion.estado != SesionSalida.Estado.VIGENTE:
            # Al cerrar una sesión también se expiran sus pases. Si solo se cerró la sesión, por
            # ejemplo a mano en la base, su código tampoco sirve.
            raise PaseVencido("El código ya no está vigente.", motivo="SESION_CERRADA", pase_id=pase.pk)
        if sesion:
            pase.estado, pase.usado_en = PaseQR.Estado.USADO, ahora
            # Sin esto, la app seguiría rotando y entregaría otro código de la misma sesión.
            sesion.estado = SesionSalida.Estado.ANULADA
            sesion.save(update_fields=["estado"])
        else:
            pase.ultimo_dia_consumido = dia
        pase.firma_hmac = firmar(pase)
        pase.save(update_fields=["estado", "usado_en", "ultimo_dia_consumido", "firma_hmac"])

    try:
        antirrepeticion.marcar(pase, dia, ahora=ahora, vence=vence)
    except redis.RedisError:
        # El consumo ya está en la base, que basta para rechazar la repetición.
        logger.exception("Pase %s consumido, pero sin marca en Redis", pase.pk)
    return pase


def _buscar(institucion_id: int, codigo: str) -> PaseQR:
    if not isinstance(codigo, str) or not FORMATO.fullmatch(codigo):
        raise PaseInvalido(motivo="FORMATO")
    # El plantel sale del JWT del guardia: un código de otro plantel es igual a uno que no existe.
    pase = PaseQR.objects.filter(institucion_id=institucion_id, hash_token=tokens.hash_token(codigo)).first()
    if pase is None:
        raise PaseInvalido(motivo="NO_EXISTE")
    return pase


def _exigir_emisor(pase: PaseQR) -> None:
    """Filas de antes de guardar el emisor: no se pueden firmar y no deben parecer alteradas."""
    if pase.emisor_id is None or pase.acceso_emitido_en is None:
        raise PaseVencido("El código ya no está vigente.", motivo="ANULADO", pase_id=pase.pk)


def _exigir_cuenta(pase: PaseQR) -> None:
    """La marca la escribe el bloqueo o la baja, aunque el worker no haya anulado la fila."""
    emisor = Emisor(pase.emisor_id, pase.institucion_id, pase.acceso_emitido_en)
    if vigencia.cuenta_revocada(emisor):
        raise PaseVencido("El código ya no está vigente.", motivo="ANULADO", pase_id=pase.pk)


def _exigir_firma(pase: PaseQR) -> None:
    if not firma_valida(pase):
        logger.error("Firma inválida en el pase %s al consumirlo", pase.pk)
        raise PaseInvalido(motivo="FIRMA_INVALIDA", pase_id=pase.pk, alterado=True)


def _exigir_disponible(pase: PaseQR, ahora: datetime, zona: ZoneInfo) -> datetime:
    """Hasta cuándo sirve hoy. Primero el consumo y luego el tiempo: usado y vencido es repetido."""
    dia, ultimo = _dia(ahora, zona), pase.ultimo_dia_consumido
    if pase.estado == PaseQR.Estado.USADO or (ultimo is not None and ultimo >= dia):
        raise PaseConsumido("El código ya se usó.", motivo="REPETIDO", pase_id=pase.pk)
    vence = pase.expira_en
    if pase.tipo == PaseQR.Tipo.ESTATICO:
        # `expira_en` es el límite del último día; los demás días rige esa misma hora local. Así
        # vale la hora firmada al emitir, aunque el colegio la haya cambiado después.
        limite = pase.expira_en.astimezone(zona).time()
        vence = min(vence, datetime.combine(dia, limite, tzinfo=zona))
    if pase.estado != PaseQR.Estado.VIGENTE or ahora >= vence:
        # En la bitácora se distingue el revocado. Al guardia se le dice lo mismo.
        motivo = "ANULADO" if pase.estado == PaseQR.Estado.ANULADO else "VENCIDO"
        raise PaseVencido("El código ya no está vigente.", motivo=motivo, pase_id=pase.pk)
    return vence


def _exigir_autorizacion(pase: PaseQR, dia: date, deps: Dependencias) -> None:
    """ms-cuidadores confirma ahora mismo a cada estudiante: una revocación corta aunque su aviso no llegue."""
    estatico = pase.tipo == PaseQR.Tipo.ESTATICO
    for estudiante_id, autorizacion_id in pase.estudiantes.values_list("estudiante_id", "autorizacion_id"):
        actual = deps.cuidadores.verificar(institucion_id=pase.institucion_id, autorizacion_id=autorizacion_id)
        if actual is None or not actual.puede_retirar:
            raise AutorizacionNegada(
                "La autorización no permite retirar al estudiante.",
                motivo=actual.motivo if actual else "SIN_AUTORIZACION", pase_id=pase.pk,
            )
        esperado = (pase.cuidador_id, estudiante_id, "TEMPORAL" if estatico else "FIJO")
        if (actual.cuidador_id, actual.estudiante_id, actual.tipo) != esperado:
            raise ServicioNoDisponible(f"La autorización {autorizacion_id} no coincide con el pase {pase.pk}.")
        # `puede_retirar` no mira el primer día: un temporal de mañana ya figura como vigente hoy.
        if estatico and not actual.fecha_inicio <= dia <= actual.fecha_fin:
            raise AutorizacionNegada(
                "La autorización no es para hoy.", motivo="FUERA_DE_RANGO", pase_id=pase.pk
            )


def _registrar_rechazo(guardia, rechazo: PaseRechazado, puerta_id: int, ip_origen: str | None) -> None:
    """Bitácora siempre; alertas, solo si cuenta. Nada de esto bloquea al guardia ni la puerta."""
    institucion_id, ahora = guardia.institucion_id, timezone.now()
    guardia_perfil_id = entero_positivo(guardia.perfil_id)
    logger.warning(
        "Código rechazado: motivo=%s pase_id=%s institucion_id=%s puerta_id=%s guardia_perfil_id=%s",
        rechazo.motivo, rechazo.pase_id, institucion_id, puerta_id, guardia_perfil_id,
    )
    avisos.auditar_rechazo(
        institucion_id=institucion_id, motivo=rechazo.motivo, puerta_id=puerta_id,
        guardia_perfil_id=guardia_perfil_id, pase_id=rechazo.pase_id, ip_origen=ip_origen,
        alterado=rechazo.alterado,
    )
    if rechazo.alterado:
        avisos.alertar_alteracion(institucion_id=institucion_id, puerta_id=puerta_id, ahora=ahora)
    if rechazo.cuenta:
        avisos.contar_y_alertar(institucion_id=institucion_id, puerta_id=puerta_id, ahora=ahora)


def _dia(ahora: datetime, zona: ZoneInfo) -> date:
    return ahora.astimezone(zona).date()
