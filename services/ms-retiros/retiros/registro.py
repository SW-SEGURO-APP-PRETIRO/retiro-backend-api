"""Registra la entrega (BE-3.5). El QR ya se consumió en la puerta; aquí no se vuelve a consumir.

Una foto para toda la confirmación. Cada estudiante entregado queda con su propio objeto cifrado:
borrar uno no borra el de otro. Quien no va en la lista no tiene fila y puede salir ese día con otro pase.
`retiro.confirmado` se encola en la misma transacción, una vez por confirmación, y el
destinatario es el padre que pidió la autorización (BE-3.6).
"""
import logging
from dataclasses import dataclass
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from retiros import consumo, publicacion, vigencia
from retiros.consumo import PaseInvalido
from retiros.almacen import Almacen, AlmacenSinConfigurar
from retiros.emision import ConflictoPase, NoEncontrado, PermisoDenegado
from retiros.firma import firma_valida
from retiros.models import EvidenciaHuerfana, PaseEstudiante, PaseQR, Retiro
from retiros.puertos import Dependencias, ServicioNoDisponible, SinAcceso
from retiros.vigencia import Emisor
from shared.drf_jwt import entero_positivo
from shared.fotos_documento import FotoDocumentoInvalidaError, cifrar_foto_documento

logger = logging.getLogger(__name__)


class SolicitudInvalida(Exception):
    """El cuerpo no corresponde al pase consumido."""


@dataclass(frozen=True)
class Registro:
    retiros: list[Retiro]
    creado: bool


class _MismoConjunto(Exception):
    def __init__(self, filas: list[Retiro]):
        self.filas = filas


def registrar(
    guardia, codigo: str, *, puerta_id: int, estudiante_ids: list[int], foto: bytes, deps: Dependencias,
    almacen: Almacen, ip_origen: str | None = None,
) -> Registro:
    """Crea una fila `Retiro` por estudiante entregado, o devuelve la misma si el conjunto ya se registró."""
    plantel = _exigir_turno(guardia, puerta_id, deps)
    institucion_id = guardia.institucion_id
    try:
        pase = consumo.reconocer(institucion_id, codigo)
    except PaseInvalido as exc:
        raise NoEncontrado("El código no es válido.") from exc
    dia = timezone.now().astimezone(plantel.zona).date()
    if not _consumido_hoy(pase, dia, plantel.zona):
        raise ConflictoPase("El código no se consumió hoy.")
    if not estudiante_ids:
        raise SolicitudInvalida("Indique al menos un estudiante.")
    if len(estudiante_ids) != len(set(estudiante_ids)):
        raise SolicitudInvalida("No repita estudiantes.")
    if len(estudiante_ids) > settings.MAX_HERMANOS_POR_PASE:
        raise SolicitudInvalida("Hay demasiados estudiantes en la entrega.")
    pedidos = set(estudiante_ids)
    del_pase = dict(pase.estudiantes.values_list("estudiante_id", "autorizacion_id"))
    if not pedidos <= del_pase.keys():
        raise SolicitudInvalida("Hay estudiantes que no están en el pase.")
    # La entrega de hoy ya quedó: repetir el mismo conjunto no vuelve a cifrar ni a preguntar.
    # Así se recupera una respuesta perdida aunque la autorización cambie después.
    # Un estático de otro día no cuenta: esa fila es de ayer y hoy todavía no se registró.
    ya = _los_de(pase.pk, dia)
    if {fila.estudiante_id for fila in ya} == pedidos:
        return Registro(ya, creado=False)
    if ya:
        raise ConflictoPase("Ese pase ya tiene otra entrega.")
    if _ya_entregados_hoy(institucion_id, dia, pedidos):
        raise ConflictoPase("El estudiante ya fue entregado hoy.")
    padre_usuario_id = _revalidar(pase, pedidos, del_pase, dia, deps)
    perfil_id = entero_positivo(guardia.perfil_id)
    if perfil_id is None:
        raise PermisoDenegado("No puede registrar el retiro en esta puerta.")

    cifrado, _mime = cifrar_foto_documento(foto)
    claves: list[tuple[int, str]] = []
    try:
        for estudiante_id in sorted(pedidos):
            clave = f"evidencias/{institucion_id}/{uuid4().hex}.fernet"
            claves.append((estudiante_id, clave))
            if not isinstance(almacen, AlmacenSinConfigurar):
                # Queda anotada antes del put: si el proceso muere, la purga la ve.
                EvidenciaHuerfana.objects.create(institucion_id=institucion_id, clave=clave)
            almacen.guardar(clave, cifrado)
        with transaction.atomic():
            bloqueado = PaseQR.objects.select_for_update().get(pk=pase.pk)
            if not firma_valida(bloqueado) or not _consumido_hoy(bloqueado, dia, plantel.zona):
                raise NoEncontrado("El código no es válido.")
            actuales = _los_de(bloqueado.pk, dia, bloquear=True)
            if {fila.estudiante_id for fila in actuales} == pedidos:
                raise _MismoConjunto(actuales)
            if actuales or _ya_entregados_hoy(institucion_id, dia, pedidos):
                raise ConflictoPase(
                    "Ese pase ya tiene otra entrega." if actuales else "El estudiante ya fue entregado hoy."
                )
            ahora = timezone.now()
            Retiro.objects.bulk_create(
                [
                    Retiro(
                        institucion_id=institucion_id,
                        pase=bloqueado,
                        guardia_perfil_id=perfil_id,
                        puerta_id=puerta_id,
                        estudiante_id=estudiante_id,
                        foto_entrega_key=clave,
                        fecha_hora=ahora,
                        fecha_local=dia,
                    )
                    for estudiante_id, clave in claves
                ]
            )
            PaseEstudiante.objects.filter(pase=bloqueado, estudiante_id__in=pedidos).update(retirado_en=ahora)
            EvidenciaHuerfana.objects.filter(clave__in=[clave for _, clave in claves]).delete()
            publicacion.anotar_retiro(
                bloqueado,
                _los_de(bloqueado.pk, dia),
                actor_id=entero_positivo(guardia.id),
                ip_origen=ip_origen,
                destinatario_id=padre_usuario_id,
            )
        logger.info(
            "Retiro registrado: pase_id=%s institucion_id=%s cantidad=%s",
            pase.pk, institucion_id, len(pedidos),
        )
        return Registro(_los_de(pase.pk, dia), creado=True)
    except _MismoConjunto as exc:
        _descartar(almacen, claves, institucion_id)
        return Registro(exc.filas, creado=False)
    except IntegrityError:
        # La transacción ya se revirtió. El ganador dejó sus filas; estas fotos no tienen dueño.
        _descartar(almacen, claves, institucion_id)
        actuales = _los_de(pase.pk, dia)
        if {fila.estudiante_id for fila in actuales} == pedidos:
            return Registro(actuales, creado=False)
        if _ya_entregados_hoy(institucion_id, dia, pedidos):
            raise ConflictoPase("El estudiante ya fue entregado hoy.")
        raise ConflictoPase("Ese pase ya tiene otra entrega.")
    except Exception:
        _descartar(almacen, claves, institucion_id)
        raise


def _exigir_turno(guardia, puerta_id: int, deps: Dependencias):
    try:
        jornada = deps.identidades.mi_jornada()
        plantel = deps.instituciones.plantel(guardia.institucion_id)
        puerta = deps.instituciones.puerta(puerta_id, guardia.institucion_id)
    except SinAcceso as exc:
        raise PermisoDenegado("No puede registrar el retiro en esta puerta.") from exc
    if jornada is None or not jornada.activa or puerta is None or not puerta.activa:
        raise PermisoDenegado("No puede registrar el retiro en esta puerta.")
    local = timezone.now().astimezone(plantel.zona)
    if local.isoweekday() not in jornada.dias or not jornada.inicio <= local.time() <= jornada.fin:
        raise PermisoDenegado("Fuera de su jornada.")
    if puerta_id != jornada.puerta_id:
        raise PermisoDenegado("Esta no es su puerta asignada.")
    return plantel


def _consumido_hoy(pase: PaseQR, dia, zona: ZoneInfo) -> bool:
    if pase.tipo == PaseQR.Tipo.DINAMICO:
        return (
            pase.estado == PaseQR.Estado.USADO
            and pase.usado_en is not None
            and pase.usado_en.astimezone(zona).date() == dia
        )
    return pase.tipo == PaseQR.Tipo.ESTATICO and pase.estado == PaseQR.Estado.VIGENTE and pase.ultimo_dia_consumido == dia


def _revalidar(pase: PaseQR, pedidos: set[int], del_pase: dict[int, int], dia, deps: Dependencias) -> int | None:
    """Comprueba la entrega y devuelve la cuenta del padre que debe recibir el aviso.

    None si ese perfil ya no es un padre activo: la entrega se registra igual y solo queda la auditoría.
    Si identidades no responde, o la entrega no tiene un solo padre, no se registra.
    """
    if pase.emisor_id is None or pase.acceso_emitido_en is None:
        raise PermisoDenegado("El código ya no está vigente.")
    emisor = Emisor(pase.emisor_id, pase.institucion_id, pase.acceso_emitido_en)
    if vigencia.cuenta_revocada(emisor):
        raise PermisoDenegado("El código ya no está vigente.")
    estatico = pase.tipo == PaseQR.Tipo.ESTATICO
    padres: set[int] = set()
    for estudiante_id in sorted(pedidos):
        autorizacion_id = del_pase[estudiante_id]
        actual = deps.cuidadores.verificar(institucion_id=pase.institucion_id, autorizacion_id=autorizacion_id)
        if actual is None or not actual.puede_retirar:
            raise PermisoDenegado("La autorización no permite retirar al estudiante.")
        esperado = (pase.cuidador_id, estudiante_id, "TEMPORAL" if estatico else "FIJO")
        if (actual.cuidador_id, actual.estudiante_id, actual.tipo) != esperado:
            raise ServicioNoDisponible(f"La autorización {autorizacion_id} no coincide con el pase {pase.pk}.")
        if estatico and not actual.fecha_inicio <= dia <= actual.fecha_fin:
            raise PermisoDenegado("La autorización no es para hoy.")
        padres.add(actual.solicitada_por_perfil_id)
        ficha = deps.estudiantes.ficha(institucion_id=pase.institucion_id, estudiante_id=estudiante_id)
        if ficha is None:
            raise ServicioNoDisponible(f"No hay ficha para el pase {pase.pk}.")
        if not ficha.activo:
            raise PermisoDenegado("El estudiante no está activo.")
    if len(padres) != 1:
        raise ServicioNoDisponible(f"La entrega del pase {pase.pk} no tiene un solo padre.")
    perfil_padre = padres.pop()
    usuario_id = deps.identidades.usuario_de_padre(perfil_id=perfil_padre, institucion_id=pase.institucion_id)
    if usuario_id is None:
        logger.warning("Entrega sin aviso al padre: pase_id=%s perfil_id=%s", pase.pk, perfil_padre)
    return usuario_id


def _los_de(pase_id: int, dia, *, bloquear: bool = False) -> list[Retiro]:
    consulta = Retiro.objects.filter(pase_id=pase_id, fecha_local=dia).order_by("estudiante_id")
    if bloquear:
        consulta = consulta.select_for_update()
    return list(consulta)


def _ya_entregados_hoy(institucion_id: int, dia, estudiante_ids: set[int]) -> bool:
    return Retiro.objects.filter(
        institucion_id=institucion_id, fecha_local=dia, estudiante_id__in=estudiante_ids
    ).exists()


def _descartar(almacen: Almacen, claves: list[tuple[int, str]], institucion_id: int) -> None:
    textos = [clave for _estudiante_id, clave in claves]
    # Sin bucket la subida no llegó a crear el objeto.
    if isinstance(almacen, AlmacenSinConfigurar):
        EvidenciaHuerfana.objects.filter(clave__in=textos).delete()
        return
    for clave in textos:
        try:
            almacen.eliminar(clave)
        except Exception:
            # La purga borra esta fila. El log conserva la clave por si la base tampoco responde.
            logger.error("Evidencia huérfana sin borrar: clave=%s", clave)
            try:
                EvidenciaHuerfana.objects.get_or_create(
                    clave=clave, defaults={"institucion_id": institucion_id}
                )
            except Exception:
                logger.error("No se pudo anotar la evidencia huérfana del plantel %s", institucion_id)
            continue
        EvidenciaHuerfana.objects.filter(clave=clave).delete()


def leer_imagen(ciphertext: bytes) -> tuple[bytes, str]:
    """Descifra en memoria. El tipo sale de la cabecera, no del nombre del archivo."""
    from shared.fotos_documento import descifrar_foto_documento

    claro, mime = descifrar_foto_documento(ciphertext)
    if mime not in ("image/png", "image/jpeg"):
        raise FotoDocumentoInvalidaError("No se pudo leer la evidencia.")
    return claro, mime
