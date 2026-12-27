"""Emisión de JWT RS256 según contracts/jwt.md. Solo `ms-auth` tiene la llave privada."""
import time
import uuid

import jwt
from django.conf import settings

from cuentas.identidades import Contexto
from shared.jwt_plazos import ROLES_CERRADOS, VIDA_ACCESS_SEGUNDOS

VIDA_REFRESH_SEGUNDOS = 604_800


def emitir_sesion(usuario_id: int, contexto: Contexto) -> dict:
    return {
        "access": _firmar(usuario_id, contexto, "access", VIDA_ACCESS_SEGUNDOS),
        "refresh": _firmar(usuario_id, contexto, "refresh", VIDA_REFRESH_SEGUNDOS),
        "expira_en": VIDA_ACCESS_SEGUNDOS,
    }


def _firmar(usuario_id: int, contexto: Contexto, tipo: str, vida: int) -> str:
    if contexto.rol not in ROLES_CERRADOS:
        raise ValueError("Rol fuera de contracts/jwt.md.")
    if (contexto.institucion_id is None) != (contexto.rol == "ADMIN_SISTEMA"):
        raise ValueError("Solo ADMIN_SISTEMA va sin plantel.")
    ahora = int(time.time())
    claims = {
        "sub": str(usuario_id),
        "perfil_id": str(contexto.perfil_id),
        "rol": contexto.rol,
        "institucion_id": contexto.institucion_id,
        "token_type": tipo,
        "jti": str(uuid.uuid4()),
        "iat": ahora,
        "exp": ahora + vida,
        "step_up": False,
    }
    return jwt.encode(claims, settings.JWT_PRIVATE_KEY, algorithm="RS256")
