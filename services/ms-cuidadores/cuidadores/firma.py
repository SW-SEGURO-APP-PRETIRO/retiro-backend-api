"""Firma HMAC-SHA256 de las autorizaciones (RS-25).

Detecta cambios hechos directamente en la base: quien la modifica no tiene la clave.
"""
import hashlib
import hmac
import json

from django.conf import settings

from cuidadores.models import AutorizacionCuidador


def firmar(autorizacion: AutorizacionCuidador) -> str:
    cuidador = autorizacion.cuidador
    aprobada = autorizacion.estado == AutorizacionCuidador.Estado.APROBADA
    datos = {
        "version": 1,
        "autorizacion_id": autorizacion.pk,
        "institucion_id": autorizacion.institucion_id,
        "estudiante_id": autorizacion.estudiante_id,
        "solicitada_por_perfil_id": autorizacion.solicitada_por_perfil_id,
        "estado": autorizacion.estado,
        "fecha_inicio": autorizacion.fecha_inicio and autorizacion.fecha_inicio.isoformat(),
        "fecha_fin": autorizacion.fecha_fin and autorizacion.fecha_fin.isoformat(),
        "cuidador_id": cuidador.pk,
        "cuidador_tipo": cuidador.tipo,
        "cuidador_es_titular": cuidador.es_titular,
        "cuidador_cedula": cuidador.cedula,
        # El fijo recibe su perfil al aprobarse la primera de sus autorizaciones. Solo se firma
        # en las aprobadas, para no invalidar las demás cuando eso ocurre.
        "cuidador_perfil_id": cuidador.perfil_id if aprobada else None,
    }
    mensaje = json.dumps(datos, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(settings.HMAC_AUTORIZACIONES_KEY, mensaje, hashlib.sha256).hexdigest()


def firma_valida(autorizacion: AutorizacionCuidador) -> bool:
    return hmac.compare_digest(firmar(autorizacion), autorizacion.firma_hmac)
