"""Validación del JWT emitido por Identidad. Ver contracts/jwt.md — el contrato completo vive ahí,
no aquí: si cambia un claim o el algoritmo, se actualiza el documento primero.

Este servicio NUNCA firma tokens, solo los valida con la llave pública de Identidad.
"""
from functools import lru_cache

import redis
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from pydantic import BaseModel

from .config import settings

bearer_scheme = HTTPBearer(auto_error=False)


class Usuario(BaseModel):
    """Lo que cada servicio sabe de quien hace la petición, sacado solo del token — nunca del cliente."""

    id: str
    rol: str
    institucion_id: int | None
    jti: str
    step_up: bool = False


@lru_cache
def _llave_publica() -> str:
    with open(settings.jwt_public_key_path, "r", encoding="utf-8") as f:
        return f.read()


def _redis_cliente() -> redis.Redis:
    return redis.from_url(settings.redis_url, decode_responses=True)


def _jti_revocado(jti: str) -> bool:
    return bool(_redis_cliente().sismember("jti_revocados", jti))


async def usuario_actual(
    credenciales: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Usuario:
    """Dependencia de FastAPI: valida firma, expiración, tipo de token y revocación (RS-05, RS-17)."""
    if credenciales is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Falta el token de autenticación.")
    try:
        claims = jwt.decode(
            credenciales.credentials,
            _llave_publica(),
            algorithms=[settings.jwt_algorithm],
        )
    except JWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token inválido o expirado.")

    if claims.get("token_type") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Este endpoint requiere un access token.")

    if _jti_revocado(claims["jti"]):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "La sesión fue revocada.")

    return Usuario(
        id=claims["sub"],
        rol=claims["rol"],
        institucion_id=claims.get("institucion_id"),
        jti=claims["jti"],
        step_up=bool(claims.get("step_up")) and claims.get("exp", 0) > claims.get("iat", 0),
    )


def requiere_rol(*roles_permitidos: str):
    """Ej.: @router.post(..., dependencies=[Depends(requiere_rol('ADMIN_ESCOLAR'))])"""

    def verificar(usuario: Usuario = Depends(usuario_actual)) -> Usuario:
        if usuario.rol not in roles_permitidos:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No tiene permiso para esta acción.")
        return usuario

    return verificar


def requiere_reautenticacion(usuario: Usuario = Depends(usuario_actual)) -> Usuario:
    """Para acciones delicadas (RS-06): exige el claim step_up vigente, no solo el access token normal."""
    if not usuario.step_up:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Esta acción requiere reautenticación reciente (POST /auth/reautenticar).",
        )
    return usuario
