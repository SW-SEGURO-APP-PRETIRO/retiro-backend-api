"""Emisión de pases (BE-3.1 y BE-3.3): sesiones con QR dinámico, solo o de hermanos, y QR estático del temporal.

El perfil, el rol y el plantel salen siempre del JWT. Cada código nuevo, también al rotar, exige
que ms-cuidadores confirme la autorización en ese momento. Las consultas a otros servicios se
hacen antes de abrir la transacción.
"""
import logging
from dataclasses import dataclass
from datetime import date, datetime

from django.db import connection, transaction
from django.db.models import TextChoices
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from retiros import copias, publicacion, tokens, vigencia
from retiros.firma import firma_valida, firmar
from retiros.horario import ROTACION, Horario
from retiros.models import PaseEstudiante, PaseQR, SesionSalida
from retiros.puertos import Dependencias, Estudiante, ServicioNoDisponible, SinAcceso, Verificacion
from retiros.vigencia import Emisor, emisor_de
from shared.drf_jwt import entero_positivo

logger = logging.getLogger(__name__)


class Modalidad(TextChoices):
    NORMAL = "NORMAL", "Normal"
    ANTICIPADA = "ANTICIPADA", "Anticipada"


class PermisoDenegado(Exception):
    """La cuenta o la autorización no permiten emitir."""


class NoEncontrado(Exception):
    """No existe para el actor. No se revela si existe y es de otra persona."""


class ConflictoPase(Exception):
    """La hora o el estado actual no permiten la operación."""


class FirmaInvalida(Exception):
    """El pase fue modificado fuera del servicio."""


@dataclass(frozen=True)
class CodigoDinamico:
    sesion: SesionSalida
    pase: PaseQR
    token: str


@dataclass(frozen=True)
class CodigoEstatico:
    pase: PaseQR
    token: str
    fecha_inicio: date
    fecha_fin: date
    # Hasta cuándo sirve hoy. None si hoy no está en el rango.
    vence_hoy_en: datetime | None
    creado: bool


def abrir_sesion(
    actor, *, autorizacion_ids: list[int], modalidad: str, deps: Dependencias, ip_origen: str | None = None,
) -> CodigoDinamico:
    """El padre o el fijo abren su sesión y reciben el primer código. Con varias autorizaciones es grupal."""
    emisor = emisor_de(actor)
    comprobadas = [_comprobar(actor, pk, deps, tipo="FIJO") for pk in autorizacion_ids]
    autorizaciones = [autorizacion for autorizacion, _ in comprobadas]
    _exigir_hermanos(actor, autorizaciones, deps)
    horario = _horario(actor, [estudiante for _, estudiante in comprobadas], deps)
    ahora = timezone.now()
    expira_en = _vencimiento_sesion(horario, modalidad, ahora)
    with transaction.atomic():
        _exigir_sin_revocar(emisor, autorizacion_ids)
        _cerrar_sesiones(actor.institucion_id, autorizacion_ids, ahora)
        sesion = SesionSalida.objects.create(
            institucion_id=actor.institucion_id,
            cuidador_id=autorizaciones[0].cuidador_id,
            inicia_en=ahora,
            expira_en=expira_en,
            modalidad=modalidad,
        )
        estudiantes = [(a.estudiante_id, a.autorizacion_id) for a in autorizaciones]
        codigo = _emitir_rotacion(sesion, estudiantes, emisor, ahora)
        # La rotación no avisa: es el mismo pase, con otro token. Solo la sesión nueva.
        publicacion.anotar_pase(codigo.pase, estudiantes, actor_id=emisor.usuario_id, ip_origen=ip_origen)
    logger.info(
        "Sesión abierta: sesion_id=%s modalidad=%s institucion_id=%s autorizacion_ids=%s expira_en=%s",
        sesion.pk, modalidad, sesion.institucion_id, autorizacion_ids, expira_en.isoformat(),
    )
    return codigo


def rotar(actor, sesion_id: int, *, deps: Dependencias) -> CodigoDinamico:
    """Reemplaza el código de la sesión. El anterior deja de valer en ese momento."""
    sesion = SesionSalida.objects.filter(pk=sesion_id, institucion_id=actor.institucion_id).first()
    if sesion is None:
        raise NoEncontrado("La sesión no existe.")
    emisor = emisor_de(actor)
    estudiantes = _estudiantes(_ultimo_pase(sesion))
    for estudiante_id, autorizacion_id in estudiantes:
        try:
            autorizacion, _ = _comprobar(actor, autorizacion_id, deps, tipo="FIJO")
        except NoEncontrado as exc:
            raise NoEncontrado("La sesión no existe.") from exc
        if (autorizacion.cuidador_id, autorizacion.estudiante_id) != (sesion.cuidador_id, estudiante_id):
            raise ServicioNoDisponible(f"La autorización {autorizacion_id} no coincide con la sesión {sesion_id}.")
    with transaction.atomic():
        _exigir_sin_revocar(emisor, [autorizacion_id for _, autorizacion_id in estudiantes])
        # Se vuelve a leer bloqueada: otra petición pudo rotarla o cerrarla mientras tanto.
        sesion = SesionSalida.objects.select_for_update().get(pk=sesion_id)
        anterior = _ultimo_pase(sesion)
        ahora = timezone.now()
        if (
            sesion.estado != SesionSalida.Estado.VIGENTE
            or anterior.estado != PaseQR.Estado.VIGENTE
            or ahora >= sesion.expira_en
        ):
            raise ConflictoPase("La sesión terminó. Abra una nueva.")
        cambiar_estado(anterior, PaseQR.Estado.EXPIRADO)
        sesion.rotacion_actual += 1
        sesion.save(update_fields=["rotacion_actual"])
        codigo = _emitir_rotacion(sesion, _estudiantes(anterior), emisor, ahora)
    logger.info("Código rotado: sesion_id=%s numero_rotacion=%s", sesion.pk, sesion.rotacion_actual)
    return codigo


def emitir_estatico(
    actor, *, autorizacion_id: int, deps: Dependencias, ip_origen: str | None = None,
) -> CodigoEstatico:
    """Código de un temporal. Repetir la llamada devuelve el mismo durante todo su rango."""
    emisor = emisor_de(actor)
    autorizacion, estudiante = _comprobar(actor, autorizacion_id, deps, tipo="TEMPORAL")
    horario = _horario(actor, [estudiante], deps)
    ahora = timezone.now()
    with transaction.atomic():
        _exigir_sin_revocar(emisor, [autorizacion_id])
        pase = (
            PaseQR.objects.filter(
                institucion_id=actor.institucion_id,
                cuidador_id=autorizacion.cuidador_id,
                tipo=PaseQR.Tipo.ESTATICO,
            )
            .order_by("-pk")
            .first()
        )
        creado = pase is None or pase.estado != PaseQR.Estado.VIGENTE
        if creado:
            # El anterior se anuló al revocar la cuenta. Si ya se usó hoy, el nuevo tampoco sirve hoy.
            # Sin emisor es anterior a guardar la cuenta: la firma no puede cuadrar y el día no es confiable.
            if pase is not None and pase.emisor_id is not None:
                _exigir_firma(pase)
                ultimo_dia = pase.ultimo_dia_consumido
            else:
                ultimo_dia = None
            expira_en = horario.vence(autorizacion.fecha_fin)
            _exigir_a_tiempo(expira_en, ahora)
            token = tokens.nuevo_token()
            estudiantes = [(autorizacion.estudiante_id, autorizacion_id)]
            pase = _crear_pase(
                estudiantes,
                token,
                emisor,
                ultimo_dia_consumido=ultimo_dia,
                institucion_id=actor.institucion_id,
                cuidador_id=autorizacion.cuidador_id,
                tipo=PaseQR.Tipo.ESTATICO,
                creado_en=ahora,
                expira_en=expira_en,
            )
            # Antes de Redis: si la copia falla, el pase y el aviso se deshacen juntos.
            publicacion.anotar_pase(pase, estudiantes, actor_id=emisor.usuario_id, ip_origen=ip_origen)
            # Dentro de la transacción: si Redis falla, el pase tampoco queda.
            copias.guardar(pase, token, ahora)
        else:
            _exigir_firma(pase)
            _exigir_a_tiempo(pase.expira_en, ahora)
            token = copias.leer(pase)
            if token is None:
                logger.warning("Sin copia del código estático: pase_id=%s", pase.pk)
                raise ConflictoPase(
                    "El código no se puede volver a mostrar. El que ya compartió sigue sirviendo; "
                    "si lo perdió, revoque la autorización y cree otra."
                )
    logger.info(
        "Código estático %s: pase_id=%s institucion_id=%s autorizacion_id=%s expira_en=%s",
        "emitido" if creado else "mostrado", pase.pk, pase.institucion_id, autorizacion_id, pase.expira_en.isoformat(),
    )
    hoy = horario.dia(ahora)
    en_rango = autorizacion.fecha_inicio <= hoy <= autorizacion.fecha_fin
    return CodigoEstatico(
        pase=pase,
        token=token,
        fecha_inicio=autorizacion.fecha_inicio,
        fecha_fin=autorizacion.fecha_fin,
        vence_hoy_en=horario.vence(hoy) if en_rango else None,
        creado=creado,
    )


def _comprobar(actor, autorizacion_id: int, deps: Dependencias, *, tipo: str) -> tuple[Verificacion, Estudiante]:
    """La autorización es del actor, está vigente hoy y el estudiante sigue activo."""
    perfil_id = entero_positivo(actor.perfil_id)
    autorizacion = deps.cuidadores.verificar(institucion_id=actor.institucion_id, autorizacion_id=autorizacion_id)
    if autorizacion is None or not _es_del_actor(actor, perfil_id, autorizacion, deps, tipo):
        logger.warning("Emisión negada: autorizacion_id=%s perfil_id=%s motivo=AJENA", autorizacion_id, perfil_id)
        raise NoEncontrado("La autorización no existe.")
    if not autorizacion.puede_retirar:
        # Al usuario no se le dice el motivo: puede ser un bloqueo que solo conoce el colegio.
        logger.warning(
            "Emisión negada: autorizacion_id=%s perfil_id=%s motivo=%s",
            autorizacion_id, perfil_id, autorizacion.motivo,
        )
        raise PermisoDenegado("La autorización no permite retirar al estudiante.")
    try:
        estudiante = deps.estudiantes.obtener(
            institucion_id=actor.institucion_id, estudiante_id=autorizacion.estudiante_id
        )
    except SinAcceso as exc:
        if actor.rol == "PADRE":
            raise PermisoDenegado("No tiene un vínculo vigente con el estudiante.") from exc
        # ms-estudiantes todavía no atiende al fijo: sin su hora de salida no se emite.
        raise ServicioNoDisponible("ms-estudiantes no permite al fijo consultar al estudiante.") from exc
    if not estudiante.activo:
        raise PermisoDenegado("El estudiante no está activo.")
    return autorizacion, estudiante


def _es_del_actor(actor, perfil_id: int | None, autorizacion: Verificacion, deps: Dependencias, tipo: str) -> bool:
    if perfil_id is None or autorizacion.tipo != tipo:
        return False
    if tipo == "TEMPORAL":
        # El temporal no tiene cuenta: solo ve su código el padre que lo autorizó.
        return actor.rol == "PADRE" and deps.cuidadores.solicitada_por(autorizacion.autorizacion_id) == perfil_id
    return autorizacion.perfil_id == perfil_id and autorizacion.es_titular == (actor.rol == "PADRE")


def _exigir_hermanos(actor, autorizaciones: list[Verificacion], deps: Dependencias) -> None:
    """Todas del mismo padre, según los otros servicios y nunca según el cuerpo de la petición."""
    if len({a.cuidador_id for a in autorizaciones}) > 1:
        raise ServicioNoDisponible("ms-cuidadores devolvió varios cuidadores para el mismo perfil.")
    if len({a.estudiante_id for a in autorizaciones}) < len(autorizaciones):
        raise ConflictoPase("Hay dos autorizaciones del mismo estudiante. Elija una.")
    if len(autorizaciones) == 1 or actor.rol == "PADRE":
        # `_comprobar` ya confirmó que son pases del propio padre, y ms-estudiantes, su vínculo con cada uno.
        return
    # A un fijo lo pueden autorizar varias familias.
    padres = {deps.cuidadores.solicitada_por(a.autorizacion_id) for a in autorizaciones}
    if len(padres) > 1 or None in padres:
        raise ConflictoPase("Solo se agrupan hermanos del mismo padre. Genere un pase por familia.")


def _horario(actor, estudiantes: list[Estudiante], deps: Dependencias) -> Horario:
    try:
        plantel = deps.instituciones.plantel(actor.institucion_id)
        horas = {
            estudiante.hora_salida_especial
            or deps.instituciones.hora_salida(institucion_id=actor.institucion_id, curso_id=estudiante.curso_id)
            for estudiante in estudiantes
        }
    except SinAcceso as exc:
        raise PermisoDenegado("La institución no se encuentra activa.") from exc
    if len(horas) > 1:
        raise ConflictoPase("Los estudiantes no salen a la misma hora. Genere un pase para cada hora.")
    (hora,) = horas
    return Horario(
        zona=plantel.zona,
        hora_salida=hora,
        holgura=plantel.holgura,
        apertura_hora=plantel.apertura,
        margen=plantel.margen,
        duracion_anticipada=plantel.duracion_anticipada,
    )


def _vencimiento_sesion(horario: Horario, modalidad: str, ahora: datetime) -> datetime:
    hoy = horario.dia(ahora)
    if modalidad == Modalidad.ANTICIPADA:
        if ahora >= horario.salida(hoy):
            raise ConflictoPase("La salida anticipada solo se genera antes de la hora de salida.")
        return ahora + horario.duracion_anticipada
    if modalidad != Modalidad.NORMAL:
        raise ConflictoPase("La modalidad no es válida.")
    # En el instante exacto de vencimiento la sesión ya estaría vencida: no se abre.
    if not horario.apertura(hoy) <= ahora < horario.vence(hoy):
        raise ConflictoPase(
            "La salida normal se abre desde la hora de apertura hasta la hora de salida más la holgura."
        )
    return horario.vence(hoy)


def _exigir_a_tiempo(expira_en: datetime, ahora: datetime) -> None:
    if ahora >= expira_en:
        raise ConflictoPase("El rango de la autorización ya terminó.")


def turno_cuenta(usuario_id: int) -> str:
    return f"cuenta:{usuario_id}"


def turno_autorizacion(institucion_id: int, autorizacion_id: int) -> str:
    return f"pases:{institucion_id}:{autorizacion_id}"


def _exigir_sin_revocar(emisor: Emisor, autorizacion_ids: list[int]) -> None:
    """Toma los turnos y comprueba que no haya llegado una revocación desde que empezó la petición.

    Siempre la cuenta, luego las autorizaciones de menor a mayor y después las filas: en otro orden, dos
    peticiones se esperarían entre sí.
    """
    tomar_turno(turno_cuenta(emisor.usuario_id))
    for autorizacion_id in sorted(autorizacion_ids):
        tomar_turno(turno_autorizacion(emisor.institucion_id, autorizacion_id))
    if vigencia.cuenta_revocada(emisor):
        logger.warning("Emisión negada: usuario_id=%s motivo=CUENTA_REVOCADA", emisor.usuario_id)
        # Igual que responde `shared/jwt_auth.py` cuando el access ya figura como revocado.
        raise AuthenticationFailed("Sesión revocada")
    if any(vigencia.autorizacion_revocada(emisor.institucion_id, pk) for pk in autorizacion_ids):
        logger.warning("Emisión negada: autorizacion_ids=%s motivo=REVOCADA", autorizacion_ids)
        raise PermisoDenegado("La autorización no permite retirar al estudiante.")


def tomar_turno(recurso: str) -> None:
    """Hace esperar a otra transacción con el mismo recurso: otra emisión, o la revocación que la anula.

    SQLite, que solo se usa en pruebas, ya admite un único escritor.
    """
    if connection.vendor != "microsoft":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SET NOCOUNT ON; DECLARE @r int; "
            "EXEC @r = sp_getapplock @Resource = %s, @LockMode = 'Exclusive', "
            "@LockOwner = 'Transaction', @LockTimeout = 10000; SELECT @r;",
            [recurso],
        )
        if cursor.fetchone()[0] < 0:
            raise ConflictoPase("Hay otra operación en curso. Intente de nuevo.")


def _cerrar_sesiones(institucion_id: int, autorizacion_ids: list[int], ahora: datetime) -> None:
    """Cierra las sesiones abiertas de estas autorizaciones: solo queda vivo el último código de cada una."""
    ids = SesionSalida.objects.filter(
        institucion_id=institucion_id,
        estado=SesionSalida.Estado.VIGENTE,
        pases__estudiantes__autorizacion_id__in=autorizacion_ids,
    ).values_list("pk", flat=True)
    for sesion in SesionSalida.objects.select_for_update().filter(pk__in=set(ids)).order_by("pk"):
        for pase in sesion.pases.filter(estado=PaseQR.Estado.VIGENTE):
            if firma_valida(pase):
                cambiar_estado(pase, PaseQR.Estado.EXPIRADO)
            else:
                # No se vuelve a firmar: eso daría por buena una fila alterada.
                logger.error("Firma inválida en el pase %s al cerrar la sesión %s", pase.pk, sesion.pk)
        vencida = ahora >= sesion.expira_en
        sesion.estado = SesionSalida.Estado.EXPIRADA if vencida else SesionSalida.Estado.ANULADA
        sesion.save(update_fields=["estado"])


def _ultimo_pase(sesion: SesionSalida) -> PaseQR:
    pase = sesion.pases.filter(numero_rotacion=sesion.rotacion_actual).first()
    if pase is None:
        logger.error("La sesión %s no tiene el pase de su rotación actual", sesion.pk)
        raise FirmaInvalida("La sesión no supera la comprobación de integridad.")
    _exigir_firma(pase)
    return pase


def _exigir_firma(pase: PaseQR) -> None:
    if not firma_valida(pase):
        logger.error("Firma inválida en el pase %s", pase.pk)
        raise FirmaInvalida("El pase no supera la comprobación de integridad.")


def _estudiantes(pase: PaseQR) -> list[tuple[int, int]]:
    return list(pase.estudiantes.order_by("estudiante_id").values_list("estudiante_id", "autorizacion_id"))


def _emitir_rotacion(
    sesion: SesionSalida, estudiantes: list[tuple[int, int]], emisor: Emisor, ahora: datetime
) -> CodigoDinamico:
    token = tokens.nuevo_token()
    pase = _crear_pase(
        estudiantes,
        token,
        emisor,
        institucion_id=sesion.institucion_id,
        cuidador_id=sesion.cuidador_id,
        tipo=PaseQR.Tipo.DINAMICO,
        sesion=sesion,
        numero_rotacion=sesion.rotacion_actual,
        creado_en=ahora,
        expira_en=min(ahora + ROTACION, sesion.expira_en),
    )
    return CodigoDinamico(sesion=sesion, pase=pase, token=token)


def _crear_pase(estudiantes: list[tuple[int, int]], token: str, emisor: Emisor, **datos) -> PaseQR:
    pase = PaseQR.objects.create(
        hash_token=tokens.hash_token(token),
        emisor_id=emisor.usuario_id,
        acceso_emitido_en=emisor.acceso_emitido_en,
        **datos,
    )
    PaseEstudiante.objects.bulk_create(
        PaseEstudiante(
            institucion_id=pase.institucion_id, pase=pase, estudiante_id=estudiante_id, autorizacion_id=autorizacion_id
        )
        for estudiante_id, autorizacion_id in estudiantes
    )
    # La firma incluye el id y los estudiantes, que solo existen después de insertar.
    pase.firma_hmac = firmar(pase)
    pase.save(update_fields=["firma_hmac"])
    return pase


def cambiar_estado(pase: PaseQR, estado: str) -> None:
    """Quien llama ya comprobó la firma."""
    pase.estado = estado
    pase.firma_hmac = firmar(pase)
    pase.save(update_fields=["estado", "firma_hmac"])
