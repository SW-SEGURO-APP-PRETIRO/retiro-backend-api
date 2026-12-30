"""Firma HMAC-SHA256 de los pases (FDP_SDI.2, FCS_COP.1).

Detecta cambios hechos directamente en la base: quien la modifica no tiene la clave. Todo cambio
legítimo comprueba primero la firma guardada y vuelve a firmar en la misma transacción.
"""
import hashlib
import hmac
import json
from datetime import UTC, datetime

from django.conf import settings

from retiros.models import PaseQR


def firmar(pase: PaseQR) -> str:
    sesion = pase.sesion
    datos = {
        "dominio": "pase-qr",
        "version": 2,
        "id": pase.pk,
        "institucion_id": pase.institucion_id,
        "cuidador_id": pase.cuidador_id,
        "tipo": pase.tipo,
        # SesionSalida no tiene firma propia: sus límites van en la de cada pase, para que nadie
        # alargue una sesión desde la base y siga rotando.
        "sesion": sesion
        and {
            "id": sesion.pk,
            "institucion_id": sesion.institucion_id,
            "cuidador_id": sesion.cuidador_id,
            "modalidad": sesion.modalidad,
            "inicia_en": _instante(sesion.inicia_en),
            "expira_en": _instante(sesion.expira_en),
        },
        "hash_token": pase.hash_token,
        "numero_rotacion": pase.numero_rotacion,
        "emisor_id": pase.emisor_id,
        "acceso_emitido_en": _instante(pase.acceso_emitido_en),
        "creado_en": _instante(pase.creado_en),
        "expira_en": _instante(pase.expira_en),
        "estado": pase.estado,
        "usado_en": _instante(pase.usado_en),
        "ultimo_dia_consumido": pase.ultimo_dia_consumido and pase.ultimo_dia_consumido.isoformat(),
        "estudiantes": sorted(pase.estudiantes.values_list("estudiante_id", "autorizacion_id")),
    }
    mensaje = json.dumps(datos, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(settings.HMAC_PASES_KEY, mensaje, hashlib.sha256).hexdigest()


def firma_valida(pase: PaseQR) -> bool:
    return hmac.compare_digest(firmar(pase).encode(), pase.firma_hmac.encode())


def _instante(valor: datetime | None) -> str | None:
    # El mismo instante se escribe siempre igual, sin importar la zona en que lo devuelva la base.
    return valor and valor.astimezone(UTC).isoformat(timespec="microseconds")
