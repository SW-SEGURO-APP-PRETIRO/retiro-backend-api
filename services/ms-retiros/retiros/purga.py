"""Borra la evidencia cuando el plazo vigente del plantel ya se cumplió.

El plazo se lee en cada vuelta. Si el colegio lo baja, la siguiente corrida borra antes.
Si ms-instituciones no responde, no se toca ese plantel. Este proceso no descifra: solo borra el objeto.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from retiros.almacen import Almacen
from retiros.models import EvidenciaHuerfana, Retiro
from retiros.puertos import Instituciones, ServicioNoDisponible

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Resultado:
    borradas: int
    fallos: int


def purgar(*, almacen: Almacen, instituciones: Instituciones, ahora=None) -> Resultado:
    ahora = ahora or timezone.now()
    borradas, fallos = _purgar_huerfanas(almacen)
    planteles = (
        Retiro.objects.exclude(foto_entrega_key="")
        .values_list("institucion_id", flat=True)
        .distinct()
    )
    for institucion_id in planteles:
        try:
            politica = instituciones.retencion(institucion_id)
        except ServicioNoDisponible as exc:
            logger.error(
                "No se leyó la retención de institucion_id=%s: %s", institucion_id, type(exc).__name__
            )
            fallos += 1
            continue
        if politica is None:
            logger.error("Institución %s sin retención; no se borra su evidencia.", institucion_id)
            fallos += 1
            continue
        try:
            corte = _corte(ahora, politica.dias, politica.zona)
        except (TypeError, ValueError, OSError) as exc:
            logger.error("Retención no usable de institucion_id=%s: %s", institucion_id, type(exc).__name__)
            fallos += 1
            continue
        pendientes = list(
            Retiro.objects.filter(institucion_id=institucion_id, fecha_hora__lt=corte)
            .exclude(foto_entrega_key="")
            .values_list("pk", flat=True)
        )
        for pk in pendientes:
            if _borrar_una(pk, almacen):
                borradas += 1
            else:
                fallos += 1
    return Resultado(borradas=borradas, fallos=fallos)


def _corte(ahora, dias: int, zona) -> datetime:
    if type(dias) is not int or not 30 <= dias <= 365:
        raise ValueError("Días de retención fuera de rango.")
    hoy = ahora.astimezone(zona).date()
    # Día local + N días <= hoy. Puede faltar un poco para las N*24 h: se borra antes, no después.
    return datetime.combine(hoy - timedelta(days=dias - 1), time.min, tzinfo=zona)


def _purgar_huerfanas(almacen: Almacen) -> tuple[int, int]:
    """Borra objetos que se subieron y no quedaron en un Retiro. No espera al plazo.

    Una fila de menos de una hora puede ser una confirmación en curso: no se toca.
    Si el Retiro ya apunta a esa clave, solo se quita la marca.
    """
    borradas = 0
    fallos = 0
    ahora = timezone.now()
    pendientes = list(EvidenciaHuerfana.objects.values_list("pk", flat=True))
    for pk in pendientes:
        try:
            with transaction.atomic():
                fila = EvidenciaHuerfana.objects.select_for_update().get(pk=pk)
                if ahora - fila.creada_en < timedelta(hours=1):
                    continue
                if Retiro.objects.filter(foto_entrega_key=fila.clave).exists():
                    fila.delete()
                    continue
                almacen.eliminar(fila.clave)
                fila.delete()
            borradas += 1
        except EvidenciaHuerfana.DoesNotExist:
            continue
        except Exception as exc:
            logger.error("No se pudo borrar la evidencia huérfana %s: %s", pk, type(exc).__name__)
            fallos += 1
    return borradas, fallos


def _borrar_una(pk: int, almacen: Almacen) -> bool:
    try:
        with transaction.atomic():
            fila = Retiro.objects.select_for_update().get(pk=pk)
            clave = fila.foto_entrega_key
            if not clave:
                return True
            almacen.eliminar(clave)
            fila.foto_entrega_key = ""
            fila.save(update_fields=["foto_entrega_key"])
    except Exception as exc:
        logger.error("No se pudo purgar el retiro %s: %s", pk, type(exc).__name__)
        return False
    return True
