"""Ciclo de vida de las autorizaciones, cupo de 5 y rango del temporal (BE-2.5).

Cada cambio de estado toma primero el turno del estudiante (`_tomar_turno`), comprueba la
firma guardada y vuelve a firmar. Lo que puede tardar (la foto, la cuenta del fijo) se hace
fuera de ese turno.
"""
import logging
import uuid
from datetime import date
from typing import Protocol

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import OuterRef, Q, QuerySet, Subquery
from django.utils import timezone

from cuidadores.bloqueos import bloqueo_activo, esta_bloqueada
from cuidadores.firma import firma_valida, firmar
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from cuidadores.puertos import CuentaRechazada
from cuidadores.services import (
    Almacen,
    Cuentas,
    PermisoDenegado,
    activar_fijo,
    asegurar_titular,
    en_conflicto,
    exigir,
    exigir_sin_conflicto,
    registrar_fijo,
    registrar_temporal,
)
from shared import event_bus
from shared.event_bus import VERSION_EVENTO

logger = logging.getLogger(__name__)
Estado = AutorizacionCuidador.Estado

CUPO = 5
MAX_DIAS_TEMPORAL = 7
# La consume ms-retiros (BE-3.3) para invalidar los pases. Propuesta en #41.
COLA_REVOCACIONES = "retiros.revocaciones"


class AutorizacionNoEncontrada(Exception):
    """No existe para el actor. No se revela si existe en otro plantel o es de otro padre."""


class ConflictoAutorizacion(Exception):
    """La operación choca con el estado actual o con el cupo."""


class FirmaInvalida(Exception):
    """La fila fue modificada fuera del servicio: se deniega la operación."""


class PersonaBloqueadaError(ConflictoAutorizacion):
    """La persona tiene un impedimento activo para retirar al estudiante."""


class CuentaPendiente(Exception):
    """La autorización quedó aprobada, pero la cuenta del fijo no se pudo crear."""


class CuentaConOtrosDatos(ConflictoAutorizacion):
    """Quedó aprobada, pero `ms-identidades` no acepta esos datos: repetir sin cambiarlos no sirve."""


class Vinculos(Protocol):
    """Consulta a `ms-estudiantes` si el padre representa hoy al estudiante.

    Si el servicio no responde debe lanzar una excepción, nunca devolver True.
    """

    def es_representante(self, *, institucion_id: int, perfil_id: int, estudiante_id: int) -> bool: ...


def vigentes(institucion_id: int, estudiante_id: int) -> QuerySet[AutorizacionCuidador]:
    """Aprobadas que no han vencido, sin comprobar la firma. Un temporal vence al terminar su último día."""
    return AutorizacionCuidador.objects.filter(
        Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=timezone.localdate()),
        institucion_id=institucion_id,
        estudiante_id=estudiante_id,
        estado=Estado.APROBADA,
    )


def esta_vigente(autorizacion: AutorizacionCuidador) -> bool:
    """Igual que `vigentes`, para una fila ya leída. Una firma alterada nunca está vigente."""
    return (
        autorizacion.estado == Estado.APROBADA
        and (autorizacion.fecha_fin is None or autorizacion.fecha_fin >= timezone.localdate())
        and firma_valida(autorizacion)
    )


def ocupan_cupo(institucion_id: int, estudiante_id: int) -> int:
    """Delegados vigentes con la firma correcta. Ni el titular ni una fila alterada cuentan."""
    filas = vigentes(institucion_id, estudiante_id).filter(cuidador__es_titular=False).select_related("cuidador")
    return sum(1 for fila in filas if firma_valida(fila))


def visibles(actor) -> QuerySet[AutorizacionCuidador]:
    """Las que el actor puede consultar. Leer no exige `step_up`."""
    consulta = (
        AutorizacionCuidador.objects.filter(institucion_id=actor.institucion_id)
        .select_related("cuidador")
        .annotate(bloqueada=bloqueo_activo())
    )
    if actor.institucion_id:
        if actor.rol == "ADMIN_ESCOLAR":
            return consulta
        if actor.rol == "PADRE":
            # Ve el nombre que él escribió: el de `Cuidador` puede venir de otro padre.
            propia = PropuestaFijo.objects.filter(
                cuidador=OuterRef("cuidador"), solicitada_por_perfil_id=OuterRef("solicitada_por_perfil_id")
            ).order_by("-pk")
            return consulta.filter(solicitada_por_perfil_id=_perfil(actor)).annotate(
                nombres_propuestos=Subquery(propia.values("nombres")[:1]),
                apellidos_propuestos=Subquery(propia.values("apellidos")[:1]),
            )
        if actor.rol == "CUIDADOR_FIJO":
            # No ve solicitudes pendientes ni rechazadas: serían de estudiantes que no le confiaron.
            return consulta.filter(
                cuidador__perfil_id=_perfil(actor),
                cuidador__es_titular=False,
                estado__in=[Estado.APROBADA, Estado.REVOCADO],
            )
    raise PermisoDenegado("Su rol no permite consultar autorizaciones.")


def obtener(actor, autorizacion_id: int) -> AutorizacionCuidador:
    autorizacion = visibles(actor).filter(pk=autorizacion_id).first()
    if autorizacion is None:
        raise AutorizacionNoEncontrada("La autorización no existe.")
    return autorizacion


def solicitar_fijo(
    actor, *, estudiante_id: int, vinculos: Vinculos, almacen: Almacen, **datos
) -> AutorizacionCuidador:
    """El padre pide autorizar a un fijo. Queda pendiente y no ocupa cupo.

    El fijo se registra antes de tomar el turno, con su foto. Si después falla la solicitud, el
    registro queda y se reutiliza al reintentar.
    """
    _exigir_representante(actor, estudiante_id, vinculos)
    _exigir_sin_bloqueo(actor.institucion_id, estudiante_id, datos.get("cedula", ""))
    cuidador = registrar_fijo(actor, almacen=almacen, **datos)
    with transaction.atomic():
        _tomar_turno(actor.institucion_id, estudiante_id)
        # Se vuelve a leer bloqueado: si mientras tanto recibió su cuenta, se firma con ese perfil.
        cuidador = Cuidador.objects.select_for_update().get(pk=cuidador.pk)
        _exigir_sin_bloqueo(actor.institucion_id, estudiante_id, cuidador.cedula)
        if not cuidador.foto_documento_key and not en_conflicto(cuidador):
            # Con un conflicto abierto la foto está en la propuesta. En otro caso, la retención borró la foto entre el registro y este paso: el padre la vuelve a enviar.
            raise ConflictoAutorizacion("La foto del cuidador ya no está disponible. Envíe de nuevo la solicitud.")
        if cuidador.autorizaciones.filter(
            estudiante_id=estudiante_id, estado__in=[Estado.PENDIENTE, Estado.APROBADA]
        ).exists():
            raise ConflictoAutorizacion("Ese cuidador ya tiene una solicitud o autorización para el estudiante.")
        return _crear(cuidador, estudiante_id, _perfil(actor), Estado.PENDIENTE)


def crear_temporal(
    actor,
    *,
    estudiante_id: int,
    fecha_inicio: date,
    fecha_fin: date,
    vinculos: Vinculos,
    almacen: Almacen,
    **datos,
) -> AutorizacionCuidador:
    """El padre autoriza a un temporal. Nace aprobada, sin intervención del colegio.

    El temporal se registra, con su foto, antes de tomar el turno. Si después no hay cupo o
    falla el alta, se borran la fila y la foto.
    """
    _exigir_representante(actor, estudiante_id, vinculos)
    _validar_rango(fecha_inicio, fecha_fin)
    _exigir_sin_bloqueo(actor.institucion_id, estudiante_id, datos.get("cedula", ""))
    _exigir_cupo(actor.institucion_id, estudiante_id)
    cuidador = registrar_temporal(actor, almacen=almacen, **datos)
    try:
        with transaction.atomic():
            _tomar_turno(actor.institucion_id, estudiante_id)
            _exigir_sin_bloqueo(actor.institucion_id, estudiante_id, cuidador.cedula)
            _exigir_cupo(actor.institucion_id, estudiante_id)
            return _crear(
                cuidador,
                estudiante_id,
                _perfil(actor),
                Estado.APROBADA,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
            )
    except Exception:
        _descartar(cuidador, almacen)
        raise


@transaction.atomic
def autorizar_titular(
    *, institucion_id: int, estudiante_id: int, perfil_id: int, cedula: str, nombres: str, apellidos: str
) -> AutorizacionCuidador:
    """Autoriza al propio padre cuando el colegio lo vincula. No ocupa cupo.

    Se puede repetir sin duplicar. Los datos vienen de otros servicios, nunca de un padre.
    """
    _tomar_turno(institucion_id, estudiante_id)
    _exigir_sin_bloqueo(institucion_id, estudiante_id, cedula)
    titular = asegurar_titular(
        institucion_id=institucion_id, perfil_id=perfil_id, cedula=cedula, nombres=nombres, apellidos=apellidos
    )
    existente = titular.autorizaciones.filter(estudiante_id=estudiante_id, estado=Estado.APROBADA).first()
    return existente or _crear(titular, estudiante_id, perfil_id, Estado.APROBADA)


def aprobar(actor, autorizacion_id: int, *, cuentas: Cuentas) -> AutorizacionCuidador:
    """El colegio aprueba a un fijo. Si sus datos están en conflicto, primero debe resolverlo.

    Primero aprueba bajo el turno del estudiante, lo que reserva el cupo. Después, ya sin el
    turno, crea la cuenta del fijo si aún no la tiene. Si la cuenta falla, la autorización
    sigue aprobada y repetir la aprobación vuelve a intentar solo la cuenta.
    """
    exigir(actor, "ADMIN_ESCOLAR")
    with transaction.atomic():
        autorizacion = _tomar(actor, autorizacion_id)
        cuidador = autorizacion.cuidador
        reintento = autorizacion.estado == Estado.APROBADA and _sin_cuenta(cuidador)
        if not reintento:
            _exigir_pendiente(autorizacion)
        exigir_sin_conflicto(cuidador, autorizacion.solicitada_por_perfil_id)
        if not reintento:
            _exigir_sin_bloqueo(actor.institucion_id, autorizacion.estudiante_id, cuidador.cedula)
            _exigir_cupo(actor.institucion_id, autorizacion.estudiante_id)
            autorizacion.acceso_emitido_por_id = actor.id
            autorizacion.acceso_emitido_en = timezone.now()
            _cambiar_estado(autorizacion, Estado.APROBADA)
    if _sin_cuenta(cuidador):
        try:
            activar_fijo(cuidador.pk, cuentas=cuentas)
        except CuentaRechazada as exc:
            logger.warning("ms-identidades rechazó la cuenta del cuidador %s", cuidador.pk)
            raise CuentaConOtrosDatos(
                "La autorización quedó aprobada, pero no se creó la cuenta del cuidador: el correo o la cédula "
                "ya pertenecen a otra cuenta. Verifique los datos con la persona."
            ) from exc
        except Exception as exc:
            logger.exception("No se creó la cuenta del cuidador %s", cuidador.pk)
            raise CuentaPendiente(
                "La autorización quedó aprobada, pero no se pudo crear la cuenta del cuidador. "
                "Repita la aprobación para reintentarlo."
            ) from exc
    return AutorizacionCuidador.objects.select_related("cuidador").get(pk=autorizacion.pk)


@transaction.atomic
def rechazar(actor, autorizacion_id: int, *, motivo: str = "") -> AutorizacionCuidador:
    """El colegio rechaza la solicitud de un fijo."""
    exigir(actor, "ADMIN_ESCOLAR")
    motivo = motivo.strip()
    if len(motivo) > 255:
        raise ValidationError({"motivo_rechazo": "El motivo admite hasta 255 caracteres."})
    autorizacion = _tomar(actor, autorizacion_id)
    _exigir_pendiente(autorizacion)
    autorizacion.rechazada_por_id = actor.id
    autorizacion.rechazada_en = timezone.now()
    autorizacion.motivo_rechazo = motivo
    return _cambiar_estado(autorizacion, Estado.RECHAZADO)


@transaction.atomic
def revocar(actor, autorizacion_id: int, *, vinculos: Vinculos) -> AutorizacionCuidador:
    """El padre o el colegio cancelan una autorización vigente. Libera el cupo.

    Al confirmarse, publica `autorizacion.revocada` para que ms-retiros invalide los pases.
    """
    exigir(actor, "PADRE", "ADMIN_ESCOLAR")
    autorizacion = _tomar(actor, autorizacion_id)
    # Quien la solicitó puede revocarla aunque `ms-estudiantes` no responda.
    if (
        actor.rol == "PADRE"
        and autorizacion.solicitada_por_perfil_id != _perfil(actor)
        and not vinculos.es_representante(
            institucion_id=actor.institucion_id,
            perfil_id=_perfil(actor),
            estudiante_id=autorizacion.estudiante_id,
        )
    ):
        raise AutorizacionNoEncontrada("La autorización no existe.")
    if autorizacion.cuidador.es_titular:
        raise ConflictoAutorizacion("El pase del padre se retira al revocar su vínculo con el estudiante.")
    if not esta_vigente(autorizacion):
        raise ConflictoAutorizacion("Solo se puede revocar una autorización vigente.")
    autorizacion.revocada_por_id = actor.id
    autorizacion.revocada_en = timezone.now()
    _cambiar_estado(autorizacion, Estado.REVOCADO)
    evento = _evento_revocada(autorizacion, actor)
    transaction.on_commit(lambda: _publicar(evento))
    return autorizacion


def verificar(*, institucion_id: int, autorizacion_id: int) -> dict:
    """Lo que ms-retiros consulta antes de emitir o validar un pase.

    `puede_retirar` solo es verdadero si la autorización está aprobada, sin vencer, con la firma
    correcta y la persona no está bloqueada para ese estudiante. Cualquier otro caso lo deniega.
    """
    autorizacion = (
        AutorizacionCuidador.objects.filter(pk=autorizacion_id, institucion_id=institucion_id)
        .select_related("cuidador")
        .first()
    )
    if autorizacion is None:
        raise AutorizacionNoEncontrada("La autorización no existe.")
    if not firma_valida(autorizacion):
        logger.error("Firma inválida en la autorización %s al verificarla", autorizacion.pk)
        motivo = "FIRMA_INVALIDA"
    elif esta_bloqueada(institucion_id, autorizacion.estudiante_id, autorizacion.cuidador.cedula):
        motivo = "PERSONA_BLOQUEADA"
    elif not esta_vigente(autorizacion):
        motivo = "NO_VIGENTE"
    else:
        motivo = "VIGENTE"
    cuidador = autorizacion.cuidador
    return {
        "autorizacion_id": autorizacion.pk,
        "institucion_id": autorizacion.institucion_id,
        "estudiante_id": autorizacion.estudiante_id,
        "cuidador_id": cuidador.pk,
        "tipo": cuidador.tipo,
        "es_titular": cuidador.es_titular,
        "perfil_id": cuidador.perfil_id,
        "estado": autorizacion.estado,
        "fecha_inicio": autorizacion.fecha_inicio,
        "fecha_fin": autorizacion.fecha_fin,
        "puede_retirar": motivo == "VIGENTE",
        "motivo": motivo,
        # No es el perfil del cuidador: si retira el fijo, el aviso de la entrega va a este padre.
        "solicitada_por_perfil_id": autorizacion.solicitada_por_perfil_id,
    }


def ficha_puerta(*, institucion_id: int, autorizacion_id: int) -> dict:
    """Nombres, cédula y la foto de quien retira, para una sola respuesta de la puerta.

    El titular no lleva foto en esta ficha: la suya vive en ms-identidades y la puerta la pide allí.
    Una firma inválida no se presenta como «no existe»: quien llama debe negar el retiro.
    """
    autorizacion = (
        AutorizacionCuidador.objects.filter(pk=autorizacion_id, institucion_id=institucion_id)
        .select_related("cuidador")
        .first()
    )
    if autorizacion is None:
        raise AutorizacionNoEncontrada("La autorización no existe.")
    if not firma_valida(autorizacion):
        logger.error("Firma inválida en la autorización %s al armar la ficha", autorizacion.pk)
        raise FirmaInvalida("La autorización no supera la comprobación de integridad.")
    cuidador = autorizacion.cuidador
    return {
        "autorizacion_id": autorizacion.pk,
        "institucion_id": autorizacion.institucion_id,
        "estudiante_id": autorizacion.estudiante_id,
        "cuidador_id": cuidador.pk,
        "es_titular": cuidador.es_titular,
        "nombres": cuidador.nombres,
        "apellidos": cuidador.apellidos,
        "numero_documento": cuidador.cedula,
        "foto_documento": None if cuidador.es_titular else _foto_para_puerta(cuidador),
    }


def _foto_para_puerta(cuidador: Cuidador) -> dict | None:
    if not cuidador.foto_documento_key:
        return None
    import base64

    from cuidadores.puertos import ServicioNoDisponible, almacen
    from shared.fotos_documento import descifrar_foto_documento

    try:
        claro, mime = descifrar_foto_documento(almacen().obtener(cuidador.foto_documento_key))
    except ServicioNoDisponible:
        raise
    except Exception as exc:
        # Sin la clave ni el objeto: el mensaje de un almacén en memoria puede citarla.
        logger.error("No se pudo leer la foto del cuidador %s: %s", cuidador.pk, type(exc).__name__)
        raise ServicioNoDisponible("No se pudo leer la foto del documento.") from exc
    texto = base64.b64encode(claro).decode("ascii")
    if not isinstance(mime, str) or not mime.startswith("image/") or len(texto) > 8_000_000:
        raise ServicioNoDisponible("No se pudo leer la foto del documento.")
    return {"contenido": texto, "tipo": mime}


def _perfil(actor) -> int:
    # En el JWT es texto y en la base es un entero: la firma y las comparaciones usan el entero.
    return int(actor.perfil_id)


def _sin_cuenta(cuidador: Cuidador) -> bool:
    return cuidador.tipo == Cuidador.Tipo.FIJO and not cuidador.es_titular and cuidador.perfil_id is None


def _exigir_representante(actor, estudiante_id: int, vinculos: Vinculos) -> None:
    exigir(actor, "PADRE")
    if not vinculos.es_representante(
        institucion_id=actor.institucion_id, perfil_id=_perfil(actor), estudiante_id=estudiante_id
    ):
        raise PermisoDenegado("El estudiante no está vinculado a su cuenta.")


def _validar_rango(inicio: date, fin: date) -> None:
    if inicio < timezone.localdate():
        raise ValidationError({"fecha_inicio": "No puede ser una fecha pasada."})
    if not 1 <= (fin - inicio).days + 1 <= MAX_DIAS_TEMPORAL:
        raise ValidationError({"fecha_fin": f"El rango debe ser de 1 a {MAX_DIAS_TEMPORAL} días."})


def _exigir_sin_bloqueo(institucion_id: int, estudiante_id: int, cedula: str) -> None:
    if esta_bloqueada(institucion_id, estudiante_id, (cedula or "").strip()):
        raise PersonaBloqueadaError("Esta persona no puede ser autorizada para retirar a este estudiante.")


def _exigir_pendiente(autorizacion: AutorizacionCuidador) -> None:
    if autorizacion.estado != Estado.PENDIENTE:
        raise ConflictoAutorizacion("La solicitud ya fue resuelta.")


def _exigir_cupo(institucion_id: int, estudiante_id: int) -> None:
    if ocupan_cupo(institucion_id, estudiante_id) >= CUPO:
        raise ConflictoAutorizacion(f"El estudiante ya tiene {CUPO} autorizaciones vigentes.")


def _tomar_turno(institucion_id: int, estudiante_id: int) -> None:
    """Hace esperar a las demás operaciones del mismo estudiante hasta el fin de la transacción.

    Bloquear filas no basta para el cupo: si aún no hay ninguna, seis altas simultáneas
    contarían cero. SQLite, que solo se usa en pruebas, ya admite un único escritor.
    """
    if connection.vendor != "microsoft":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SET NOCOUNT ON; DECLARE @r int; "
            "EXEC @r = sp_getapplock @Resource = %s, @LockMode = 'Exclusive', "
            "@LockOwner = 'Transaction', @LockTimeout = 10000; SELECT @r;",
            [f"autorizaciones:{institucion_id}:{estudiante_id}"],
        )
        if cursor.fetchone()[0] < 0:
            raise ConflictoAutorizacion("Hay otra operación en curso para el estudiante. Intente de nuevo.")


def _tomar(actor, autorizacion_id: int) -> AutorizacionCuidador:
    """Bloquea la autorización dentro del plantel del actor y comprueba su firma."""
    consulta = AutorizacionCuidador.objects.filter(pk=autorizacion_id, institucion_id=actor.institucion_id)
    estudiante_id = consulta.values_list("estudiante_id", flat=True).first()
    if estudiante_id is None:
        raise AutorizacionNoEncontrada("La autorización no existe.")
    _tomar_turno(actor.institucion_id, estudiante_id)
    autorizacion = consulta.select_for_update().select_related("cuidador").get()
    if not firma_valida(autorizacion):
        logger.error("Firma inválida en la autorización %s", autorizacion.pk)
        raise FirmaInvalida("La autorización no supera la comprobación de integridad.")
    return autorizacion


def _crear(
    cuidador: Cuidador, estudiante_id: int, perfil_id: int, estado: str, **rango
) -> AutorizacionCuidador:
    autorizacion = AutorizacionCuidador.objects.create(
        institucion_id=cuidador.institucion_id,
        cuidador=cuidador,
        estudiante_id=estudiante_id,
        solicitada_por_perfil_id=perfil_id,
        estado=estado,
        **rango,
    )
    # La firma incluye el id, que solo existe después de insertar.
    autorizacion.firma_hmac = firmar(autorizacion)
    autorizacion.save(update_fields=["firma_hmac"])
    return autorizacion


def _cambiar_estado(autorizacion: AutorizacionCuidador, estado: str) -> AutorizacionCuidador:
    autorizacion.estado = estado
    autorizacion.firma_hmac = firmar(autorizacion)
    autorizacion.save()
    return autorizacion


def _descartar(cuidador: Cuidador, almacen: Almacen) -> None:
    """Borra un temporal recién registrado, y su foto, cuando su autorización no llega a crearse."""
    try:
        Cuidador.objects.filter(pk=cuidador.pk).delete()
        almacen.eliminar(cuidador.foto_documento_key)
    except Exception:
        logger.exception("Quedó un temporal sin autorización: %s", cuidador.pk)


def _evento_revocada(autorizacion: AutorizacionCuidador, actor) -> dict:
    # Sin nombres ni cédula: solo identificadores.
    return {
        "version": VERSION_EVENTO,
        "event_id": str(uuid.uuid4()),
        "tipo": "autorizacion.revocada",
        "ocurrido_en": autorizacion.revocada_en.isoformat(),
        "institucion_id": autorizacion.institucion_id,
        "actor_id": int(actor.id),
        "autorizacion_id": autorizacion.pk,
        "estudiante_id": autorizacion.estudiante_id,
        "cuidador_id": autorizacion.cuidador_id,
        "perfil_id": autorizacion.cuidador.perfil_id,
        "revocada_en": autorizacion.revocada_en.isoformat(),
    }


def _publicar(evento: dict) -> None:
    """Corre después del commit: la revocación ya quedó guardada y no se deshace."""
    try:
        event_bus.publicar(COLA_REVOCACIONES, evento)
    except Exception:
        logger.exception(
            "No se publicó autorizacion.revocada (autorizacion_id=%s, event_id=%s)",
            evento["autorizacion_id"],
            evento["event_id"],
        )
