"""Tokens vigentes de cada cuenta, en Redis, para poder revocarlos antes de su `exp`.

`sesiones:<usuario_id>` es un hash `jti -> "exp:sesion"`. La sesión es el `jti` del refresh con el
que se ingresó: agrupa los access que salieron de él, para que cerrar sesión los corte todos.

Quien emite o revoca tiene bloqueada la fila de la cuenta: así ningún token queda sin anotar.
"""
import time

from cuentas import almacen
from cuentas.almacen import sin_redis_es_503
from shared.jwt_auth import clave_jti_revocado

VIDA_REFRESH_SEGUNDOS = 604_800


def anotar(usuario_id: int, sesion: str, jti: str, exp: int) -> None:
    ahora = int(time.time())
    with sin_redis_es_503():
        vencidos = [otro for otro, (vence, _) in _vigentes(usuario_id).items() if vence <= ahora]
        orden = almacen.cliente.pipeline()
        if vencidos:
            orden.hdel(_clave(usuario_id), *vencidos)
        orden.hset(_clave(usuario_id), jti, f"{exp}:{sesion}")
        # Ningún token dura más que un refresh: al vencer la clave ya no queda ninguno vivo.
        orden.expire(_clave(usuario_id), VIDA_REFRESH_SEGUNDOS)
        orden.execute()


def de_token(usuario_id: int, jti: str) -> str:
    """Sesión a la que pertenece un token."""
    with sin_redis_es_503():
        return _vigentes(usuario_id).get(jti, (0, jti))[1]


def revocada(jti: str) -> bool:
    with sin_redis_es_503():
        return bool(almacen.cliente.exists(clave_jti_revocado(jti)))


def revocar(usuario_id: int, tokens: dict[str, int]) -> None:
    """Revoca cada `jti` hasta su `exp`. Los nueve servicios miran esa clave en cada petición."""
    ahora = int(time.time())
    with sin_redis_es_503():
        orden = almacen.cliente.pipeline()
        for jti, exp in tokens.items():
            if exp > ahora:
                orden.set(clave_jti_revocado(jti), "1", ex=exp - ahora)
            orden.hdel(_clave(usuario_id), jti)
        orden.execute()


def vigentes(usuario_id: int, sesion: str | None = None) -> dict[str, int]:
    """`{jti: exp}` de una sesión o, sin ella, de toda la cuenta."""
    with sin_redis_es_503():
        guardados = _vigentes(usuario_id)
    return {jti: exp for jti, (exp, suya) in guardados.items() if sesion in (None, suya)}


def _vigentes(usuario_id: int) -> dict[str, tuple[int, str]]:
    guardados = {}
    for jti, valor in almacen.cliente.hgetall(_clave(usuario_id)).items():
        exp, _, sesion = valor.partition(":")
        guardados[jti] = (int(exp), sesion)
    return guardados


def _clave(usuario_id: int) -> str:
    return f"sesiones:{usuario_id}"
