"""Emisión y lectura de JWT RS256 según contracts/jwt.md. Solo `ms-auth` tiene la llave privada."""
import logging
import time
import uuid

import jwt
from django.conf import settings
from rest_framework.exceptions import AuthenticationFailed

from cuentas import sesiones
from cuentas.errores import SesionInvalida
from cuentas.identidades import Contexto
from cuentas.sesiones import VIDA_REFRESH_SEGUNDOS
from shared.jwt_auth import validar_access
from shared.jwt_plazos import ROLES_CERRADOS, VIDA_ACCESS_SEGUNDOS, VIDA_STEP_UP_SEGUNDOS

logger = logging.getLogger(__name__)


def emitir_sesion(usuario_id: int, contexto: Contexto) -> dict | None:
    """`None` si el plantel está suspendido: el ingreso responde igual que con una clave incorrecta."""
    sesion = str(uuid.uuid4())
    try:
        refresh = _emitir(usuario_id, contexto, "refresh", VIDA_REFRESH_SEGUNDOS, sesion=sesion, jti=sesion)
        access = _emitir(usuario_id, contexto, "access", VIDA_ACCESS_SEGUNDOS, sesion=sesion)
    except SesionInvalida:
        return None
    return {"access": access, "refresh": refresh, "expira_en": VIDA_ACCESS_SEGUNDOS}


def emitir_access(usuario_id: int, contexto: Contexto, *, sesion: str, step_up: bool = False) -> dict:
    """Lanza `SesionInvalida` si el plantel está suspendido."""
    vida = VIDA_STEP_UP_SEGUNDOS if step_up else VIDA_ACCESS_SEGUNDOS
    access = _emitir(usuario_id, contexto, "access", vida, sesion=sesion, step_up=step_up)
    return {"access": access, "expira_en": vida, "step_up": step_up}


def leer(token: str, tipo: str) -> dict:
    """Comprueba firma, plazo y tipo. La revocación se mira aparte, con la cuenta bloqueada."""
    try:
        claims = jwt.decode(
            token, settings.JWT_PUBLIC_KEY, algorithms=["RS256"], options={"require": ["exp", "iat", "sub", "jti"]}
        )
        if tipo == "access":
            validar_access(claims)
    except (jwt.InvalidTokenError, AuthenticationFailed) as exc:
        raise SesionInvalida from exc
    if claims.get("token_type") != tipo or (tipo == "refresh" and claims.get("step_up") is not False):
        raise SesionInvalida
    return claims


def _emitir(
    usuario_id: int, contexto: Contexto, tipo: str, vida: int, *, sesion: str, jti: str = "", step_up: bool = False
) -> str:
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
        "jti": jti or str(uuid.uuid4()),
        "iat": ahora,
        "exp": ahora + vida,
        "step_up": step_up,
    }
    # Se anota antes de entregarlo: un token que no está en la lista no se podría revocar.
    sesiones.anotar(usuario_id, sesion, claims["jti"], claims["exp"], contexto.institucion_id)
    # Se mira después de anotar. Si la suspensión llega antes de esta línea, se ve aquí; si llega
    # después, el token ya está en la lista que cierra `consumir_revocaciones`.
    if contexto.institucion_id and sesiones.plantel_suspendido(contexto.institucion_id):
        logger.warning("Token negado: plantel=%s suspendido cuenta=%s", contexto.institucion_id, usuario_id)
        sesiones.revocar(usuario_id, {claims["jti"]: claims["exp"]})
        raise SesionInvalida
    return jwt.encode(claims, settings.JWT_PRIVATE_KEY, algorithm="RS256")
