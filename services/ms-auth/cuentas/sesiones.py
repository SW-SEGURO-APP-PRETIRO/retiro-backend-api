"""Tokens vigentes de cada cuenta, en Redis, para poder revocarlos antes de su `exp`.

`sesiones:<usuario_id>` es un hash `jti -> "exp:sesion:plantel"`. La sesión es el `jti` del refresh con
el que se ingresó: agrupa los access que salieron de él, para que cerrar sesión los corte todos. El
plantel va vacío en `ADMIN_SISTEMA`; las sesiones anteriores a la lectura de `auth.revocaciones` no
traen ese tercer dato. `sesiones_plantel:<institucion_id>` guarda qué cuentas recibieron tokens allí.

Quien emite o revoca tiene bloqueada la fila de la cuenta: así ningún token queda sin anotar.
"""
import time

from cuentas import almacen
from cuentas.almacen import sin_redis_es_503
from shared.jwt_auth import clave_jti_revocado

VIDA_REFRESH_SEGUNDOS = 604_800
# Lo escribe `ms-instituciones` antes de avisar por la cola, y lo limpia al reactivar.
SUSPENDIDAS = "instituciones_suspendidas"


def anotar(usuario_id: int, sesion: str, jti: str, exp: int, institucion_id: int | None) -> None:
    ahora = int(time.time())
    with sin_redis_es_503():
        vencidos = [otro for otro, (vence, *_) in _vigentes(usuario_id).items() if vence <= ahora]
        orden = almacen.cliente.pipeline()
        if vencidos:
            orden.hdel(_clave(usuario_id), *vencidos)
        orden.hset(_clave(usuario_id), jti, f"{exp}:{sesion}:{institucion_id or ''}")
        # Ningún token dura más que un refresh: al vencer la clave ya no queda ninguno vivo.
        orden.expire(_clave(usuario_id), VIDA_REFRESH_SEGUNDOS)
        if institucion_id:
            orden.sadd(_clave_plantel(institucion_id), usuario_id)
            orden.expire(_clave_plantel(institucion_id), VIDA_REFRESH_SEGUNDOS)
        orden.execute()


def de_token(usuario_id: int, jti: str) -> str:
    """Sesión a la que pertenece un token."""
    with sin_redis_es_503():
        return _vigentes(usuario_id).get(jti, (0, jti, None))[1]


def tiene_plantel(usuario_id: int, jti: str) -> bool:
    """Falso si el token no está en la lista o es de antes de anotar el plantel."""
    with sin_redis_es_503():
        return _vigentes(usuario_id).get(jti, (0, jti, None))[2] is not None


def plantel_suspendido(institucion_id: int) -> bool:
    with sin_redis_es_503():
        return bool(almacen.cliente.sismember(SUSPENDIDAS, str(institucion_id)))


def cuentas_de_plantel(institucion_id: int) -> list[int]:
    with sin_redis_es_503():
        return sorted(int(usuario_id) for usuario_id in almacen.cliente.smembers(_clave_plantel(institucion_id)))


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
    return {jti: exp for jti, (exp, suya, _) in guardados.items() if sesion in (None, suya)}


def vigentes_en_plantel(usuario_id: int, institucion_id: int) -> dict[str, int]:
    """`{jti: exp}` de una cuenta en ese plantel. Incluye los que no tienen plantel anotado."""
    with sin_redis_es_503():
        guardados = _vigentes(usuario_id)
    return {jti: exp for jti, (exp, _, plantel) in guardados.items() if plantel in (None, str(institucion_id))}


def _vigentes(usuario_id: int) -> dict[str, tuple[int, str, str | None]]:
    guardados = {}
    for jti, valor in almacen.cliente.hgetall(_clave(usuario_id)).items():
        exp, sesion, *plantel = valor.split(":")
        guardados[jti] = (int(exp), sesion, plantel[0] if plantel else None)
    return guardados


def _clave(usuario_id: int) -> str:
    return f"sesiones:{usuario_id}"


def _clave_plantel(institucion_id: int) -> str:
    return f"sesiones_plantel:{institucion_id}"
