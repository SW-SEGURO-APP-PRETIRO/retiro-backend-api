"""Puerto fail-closed y adaptador HTTP reutilizable hacia ms-auth, más derivación Argon2id."""
import json
import logging
import re
import threading
from typing import Protocol

import urllib3
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.views.decorators.debug import sensitive_variables

from instituciones.models import Institucion
from instituciones.services.excepciones import ConflictoInstitucionError, ProvisionadorCuentaError

logger = logging.getLogger(__name__)

ARGON2_MIN_MEMORY_COST = 19456
ARGON2_MIN_TIME_COST = 2
ARGON2_MIN_PARALLELISM = 1
_ARGON2ID_PARAMS_RE = re.compile(r"^argon2\$argon2id\$v=\d+\$m=(\d+),t=(\d+),p=(\d+)\$")


@sensitive_variables("contrasena")
def derivar_hash_argon2id(contrasena: str) -> str:
    """Deriva un hash Argon2id verificado con parámetros mínimos OWASP (m>=19456, t>=2, p>=1)."""
    password_hash = make_password(contrasena, hasher="argon2")
    match = _ARGON2ID_PARAMS_RE.match(password_hash or "")
    if not match:
        raise RuntimeError("El hasher configurado no generó un hash Argon2id válido.")
    memoria, iteraciones, paralelismo = (int(grupo) for grupo in match.groups())
    if (
        memoria < ARGON2_MIN_MEMORY_COST
        or iteraciones < ARGON2_MIN_TIME_COST
        or paralelismo < ARGON2_MIN_PARALLELISM
    ):
        raise RuntimeError("Los parámetros de Argon2id no cumplen el mínimo requerido.")
    return password_hash


class ProvisionadorCuentaPort(Protocol):
    """Puerto para coordinar el alta, activación, desactivación y compensación del primer Administrador Escolar."""

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int: ...

    def activar_postulante(self, *, institucion: Institucion) -> None: ...

    def desactivar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
    ) -> None: ...

    def compensar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
        correo: str | None = None,
    ) -> None: ...


class ProvisionadorNoDisponible:
    """Implementación fail-closed cuando ms-auth no está configurado."""

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede guardar la credencial del administrador escolar."
        )

    def activar_postulante(self, *, institucion: Institucion) -> None:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede activar la credencial del administrador escolar."
        )

    def desactivar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
    ) -> None:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede desactivar la credencial del administrador escolar."
        )

    def compensar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
        correo: str | None = None,
    ) -> None:
        raise ProvisionadorCuentaError(
            "El provisionador de cuentas (ms-auth) no está configurado; no se puede compensar la cuenta postulante."
        )


class HttpProvisionadorCuenta:
    """Adaptador HTTP con pool urllib3 reutilizable hacia los endpoints internos de ms-auth."""

    def __init__(self, base_url: str, *, timeout: float = 5.0, internal_token: str = "") -> None:
        token_limpio = internal_token.strip()
        if not token_limpio:
            raise ValueError("INTERNAL_SERVICE_TOKEN es obligatorio para HttpProvisionadorCuenta.")
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._internal_token = token_limpio
        self._http = urllib3.PoolManager(num_pools=4, maxsize=10, retries=False)

    def _post_json(self, path: str, payload: dict, *, conflicto_en_409: bool = False) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Internal-Service-Token": self._internal_token,
        }
        body = json.dumps(payload).encode("utf-8")
        try:
            resp = self._http.request(
                "POST",
                f"{self._base_url}{path}",
                body=body,
                headers=headers,
                timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
            )
            if conflicto_en_409 and resp.status == 409:
                raise ConflictoInstitucionError(
                    "El correo o la cédula del administrador escolar ya se encuentran registrados."
                )
            if not (200 <= resp.status < 300):
                raise ProvisionadorCuentaError(
                    f"ms-auth respondió estado HTTP {resp.status} al provisionar la cuenta."
                )
            raw = resp.data.decode("utf-8") or "{}"
            data = json.loads(raw)
        except (urllib3.exceptions.HTTPError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            raise ProvisionadorCuentaError(
                "No se pudo comunicar con ms-auth para persistir, activar o compensar la credencial."
            ) from exc
        if not isinstance(data, dict):
            raise ProvisionadorCuentaError("Respuesta inválida de ms-auth al provisionar la cuenta.")
        return data

    def registrar_postulante(self, *, institucion: Institucion, admin_escolar: dict) -> int:
        if "contrasena" in admin_escolar:
            raise ValueError("No se permite enviar contraseña en claro al provisionador.")
        payload = {
            "institucion_id": institucion.pk,
            "correo": admin_escolar["correo"],
            "cedula": admin_escolar["cedula"],
            "nombres": admin_escolar["nombres"],
            "apellidos": admin_escolar["apellidos"],
            "telefono": admin_escolar.get("telefono", ""),
            "password_hash": admin_escolar["password_hash"],
            "contrasena_temporal": False,
        }
        data = self._post_json("/api/v1/auth/internos/postulantes/", payload, conflicto_en_409=True)
        usuario_id = data.get("usuario_id") if data.get("usuario_id") is not None else data.get("id")
        if isinstance(usuario_id, bool) or not isinstance(usuario_id, int) or usuario_id <= 0:
            raise ProvisionadorCuentaError(
                "ms-auth no devolvió un identificador válido para el administrador postulado."
            )
        return usuario_id

    def activar_postulante(self, *, institucion: Institucion) -> None:
        payload = {
            "institucion_id": institucion.pk,
            "usuario_id": institucion.creada_por_id,
        }
        self._post_json(f"/api/v1/auth/internos/postulantes/{institucion.pk}/activar/", payload)

    def desactivar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
    ) -> None:
        payload = {
            "institucion_id": institucion_id,
            "usuario_id": usuario_id,
        }
        self._post_json(f"/api/v1/auth/internos/postulantes/{institucion_id}/desactivar/", payload)

    def compensar_postulante(
        self,
        *,
        institucion_id: int,
        usuario_id: int | None = None,
        correo: str | None = None,
    ) -> None:
        payload = {
            "institucion_id": institucion_id,
            "usuario_id": usuario_id,
            "correo": correo,
        }
        self._post_json(f"/api/v1/auth/internos/postulantes/{institucion_id}/compensar/", payload)


_provisionador_lock = threading.Lock()
_provisionador_cuenta: ProvisionadorCuentaPort | None = None
_http_provisionador_cache: tuple[tuple[str, float, str], HttpProvisionadorCuenta] | None = None


def get_provisionador_cuenta() -> ProvisionadorCuentaPort:
    global _http_provisionador_cache
    if _provisionador_cuenta is not None:
        return _provisionador_cuenta
    ms_auth_url = getattr(settings, "MS_AUTH_URL", "").strip().rstrip("/")
    internal_token = getattr(settings, "INTERNAL_SERVICE_TOKEN", "").strip()
    if ms_auth_url and internal_token:
        timeout = float(getattr(settings, "MS_AUTH_TIMEOUT_SECONDS", 5.0))
        clave = (ms_auth_url, timeout, internal_token)
        with _provisionador_lock:
            if _http_provisionador_cache is None or _http_provisionador_cache[0] != clave:
                _http_provisionador_cache = (
                    clave,
                    HttpProvisionadorCuenta(
                        ms_auth_url,
                        timeout=timeout,
                        internal_token=internal_token,
                    ),
                )
            return _http_provisionador_cache[1]
    if ms_auth_url and not internal_token:
        logger.error(
            "MS_AUTH_URL está definido pero INTERNAL_SERVICE_TOKEN está vacío; se deshabilita el provisionador (fail-closed)."
        )
    return ProvisionadorNoDisponible()


def set_provisionador_cuenta(provisionador: ProvisionadorCuentaPort | None) -> None:
    global _provisionador_cuenta, _http_provisionador_cache
    with _provisionador_lock:
        _provisionador_cuenta = provisionador
        if provisionador is None:
            _http_provisionador_cache = None


def _compensar_postulante_seguro(
    prov: ProvisionadorCuentaPort,
    *,
    institucion_id: int,
    usuario_id: int | None = None,
    correo: str | None = None,
) -> None:
    if isinstance(prov, ProvisionadorNoDisponible):
        return
    try:
        prov.compensar_postulante(
            institucion_id=institucion_id,
            usuario_id=usuario_id,
            correo=correo,
        )
    except Exception:  # noqa: BLE001
        logger.error(
            "No se pudo compensar la cuenta postulante en ms-auth para institucion_id=%s (usuario_id=%s).",
            institucion_id,
            usuario_id,
            exc_info=True,
        )
