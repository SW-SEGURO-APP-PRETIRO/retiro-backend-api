"""Retención de la foto del documento (BE-2.6, docs/database-model.md).

La foto del fijo y del temporal se conserva mientras la persona tenga al menos una autorización
pendiente o vigente. Cuando todas quedan rechazadas, revocadas o completadas, se borra del
almacén. Lo ejecuta un cron con `manage.py aplicar_retencion`.
"""
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from cuidadores.autorizaciones import _cambiar_estado, _tomar_turno
from cuidadores.firma import firma_valida
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from cuidadores.services import Almacen

logger = logging.getLogger(__name__)
Estado = AutorizacionCuidador.Estado

VIVAS = [Estado.PENDIENTE, Estado.APROBADA]
# Un cuidador sin autorizaciones puede estar a mitad de una solicitud: se espera antes de borrar.
ESPERA_SIN_AUTORIZACIONES = timedelta(days=1)


@dataclass
class Resultado:
    completadas: int = 0
    fotos_borradas: int = 0
    fallos: int = 0


def aplicar(*, almacen: Almacen) -> Resultado:
    resultado = Resultado()
    completar_vencidas(resultado)
    purgar_fotos(resultado, almacen=almacen)
    return resultado


def completar_vencidas(resultado: Resultado) -> None:
    """Pasa a `COMPLETADA` cada temporal aprobado cuyo último día ya terminó."""
    hoy = timezone.localdate()
    vencidas = AutorizacionCuidador.objects.filter(estado=Estado.APROBADA, fecha_fin__lt=hoy)
    for pk, institucion_id, estudiante_id in vencidas.values_list("pk", "institucion_id", "estudiante_id"):
        with transaction.atomic():
            _tomar_turno(institucion_id, estudiante_id)
            fila = vencidas.select_for_update().select_related("cuidador").filter(pk=pk).first()
            if fila is None:
                continue
            if not firma_valida(fila):
                # Una fila alterada no se vuelve a firmar: queda para revisión.
                logger.error("Firma inválida en la autorización %s: no se completa", pk)
                resultado.fallos += 1
                continue
            _cambiar_estado(fila, Estado.COMPLETADA)
            resultado.completadas += 1


def purgar_fotos(resultado: Resultado, *, almacen: Almacen) -> None:
    """Borra las fotos y los correos de quien ya no tiene autorizaciones vivas."""
    limite = timezone.now() - ESPERA_SIN_AUTORIZACIONES
    candidatos = (
        Cuidador.objects.filter(es_titular=False)
        .annotate(
            con_datos=Exists(_con_datos(OuterRef("pk"))),
            viva=Exists(AutorizacionCuidador.objects.filter(cuidador=OuterRef("pk"), estado__in=VIVAS)),
            alguna=Exists(AutorizacionCuidador.objects.filter(cuidador=OuterRef("pk"))),
        )
        .filter(
            Q(alguna=True) | Q(creado_en__lt=limite), ~Q(foto_documento_key="") | Q(con_datos=True), viva=False
        )
    )
    for pk in candidatos.values_list("pk", flat=True):
        try:
            if _purgar(pk, almacen, limite):
                resultado.fotos_borradas += 1
        except Exception:
            logger.exception("No se pudo borrar la foto del cuidador %s", pk)
            resultado.fallos += 1


def _con_datos(cuidador):
    """Propuestas del fijo que aún guardan una foto o un correo."""
    return PropuestaFijo.objects.filter(cuidador=cuidador).exclude(foto_documento_key="", correo_cifrado="")


@transaction.atomic
def _purgar(cuidador_id: int, almacen: Almacen, limite) -> bool:
    # Bloqueado: una solicitud que reutiliza a este fijo espera y, si la foto ya no está, se rechaza.
    cuidador = Cuidador.objects.select_for_update().get(pk=cuidador_id)
    autorizaciones = AutorizacionCuidador.objects.filter(cuidador=cuidador)
    if (
        cuidador.es_titular
        or not (cuidador.foto_documento_key or _con_datos(cuidador).exists())
        or autorizaciones.filter(estado__in=VIVAS).exists()
        or (not autorizaciones.exists() and cuidador.creado_en >= limite)
    ):
        return False
    # Primero el objeto: si falla, la clave se conserva y el siguiente cron lo reintenta.
    tenia_foto = bool(cuidador.foto_documento_key)
    for fila in [cuidador, *cuidador.propuestas.select_for_update().exclude(foto_documento_key="")]:
        if fila.foto_documento_key:
            almacen.eliminar(fila.foto_documento_key)
            fila.foto_documento_key = ""
            fila.save(update_fields=["foto_documento_key"])
    # Las filas y la huella se conservan: si alguien vuelve a registrarlo con otro correo, se detecta.
    cuidador.propuestas.filter(estado=PropuestaFijo.Estado.CONFLICTO).update(estado=PropuestaFijo.Estado.DESCARTADA)
    cuidador.propuestas.update(correo_cifrado="")
    return tenia_foto
