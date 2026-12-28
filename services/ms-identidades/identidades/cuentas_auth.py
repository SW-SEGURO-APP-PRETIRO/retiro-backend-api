"""Cuentas de `ms-auth`, por sus rutas `/internos/cuentas/` (BE-1.8).

Orden que fija `ms-auth`: crear la cuenta `PENDIENTE`, guardar aquí perfil y membresía y, al final,
activarla. Al activarla, `ms-auth` genera la clave temporal y la envía por correo: este servicio
nunca la ve.
"""
import json
import logging
from typing import Protocol

import urllib3
from django.conf import settings
from django.core.exceptions import ValidationError

from identidades.errores import ServicioNoDisponible
from identidades.services import ConflictoMembresia

logger = logging.getLogger(__name__)

RUTA = "/api/v1/auth/internos/cuentas/"


class CorreoConCuenta(ConflictoMembresia):
    """El correo ya tiene una cuenta. `usuario_id` es la de `ms-auth` (#105), o `None` si no la dice.

    `ms-auth` no decide si es la misma persona: quien la usa compara cédula, rol y plantel.
    """

    def __init__(self, mensaje: str, usuario_id: int | None):
        super().__init__(mensaje)
        self.usuario_id = usuario_id


class Cuentas(Protocol):
    def crear(self, correo: str) -> int:
        """`usuario_id` de una cuenta `PENDIENTE`. Repetirla antes de activar devuelve la misma."""

    def activar(self, usuario_id: int) -> None:
        """Envía la clave temporal y activa la cuenta. Si la clave anterior sigue vigente, no envía otra."""


class CuentasHttp:
    def __init__(self, url: str, token: str, espera: float):
        self._url = f"{url.rstrip('/')}{RUTA}"
        self._token = token
        # Sin reintentos: `activar` envía un correo, y repetirla a ciegas podría enviar dos.
        self._http = urllib3.PoolManager(
            maxsize=4, retries=False, timeout=urllib3.Timeout(connect=2.0, read=espera)
        )

    def crear(self, correo: str) -> int:
        estado, datos = self._pedir(
            self._url, {"correo": correo}, conflicto="El correo ya tiene una cuenta. Use otro correo.", con_cuenta=True
        )
        usuario_id = datos.get("usuario_id")
        # bool es subclase de int: True no es un id.
        if estado != 201 or type(usuario_id) is not int or usuario_id < 1:
            logger.error("ms-auth respondió %s sin un usuario_id válido", estado)
            raise ServicioNoDisponible
        return usuario_id

    def activar(self, usuario_id: int) -> None:
        estado, _ = self._pedir(
            f"{self._url}{usuario_id}/activar/", {}, conflicto="La cuenta está bloqueada en ms-auth."
        )
        if estado != 200:
            logger.error("ms-auth respondió %s al activar la cuenta %s", estado, usuario_id)
            raise ServicioNoDisponible

    def _pedir(self, url: str, cuerpo: dict, *, conflicto: str, con_cuenta: bool = False) -> tuple[int, dict]:
        cabeceras = {"X-Internal-Service-Token": self._token, "Content-Type": "application/json"}
        try:
            r = self._http.request("POST", url, headers=cabeceras, body=json.dumps(cuerpo))
        # TimeoutError y OSError: errores de socket que urllib3 no siempre envuelve.
        except (urllib3.exceptions.HTTPError, TimeoutError, OSError) as exc:
            # Sin la URL completa ni el cuerpo: el cuerpo lleva el correo.
            logger.error("ms-auth no respondió: %s", type(exc).__name__)
            raise ServicioNoDisponible from exc
        if r.status == 409:
            if con_cuenta:
                raise CorreoConCuenta(conflicto, _cuenta_en_conflicto(r.data))
            raise ConflictoMembresia(conflicto)
        if r.status == 400:
            # Este servicio ya validó el correo con la misma regla: no debería pasar.
            raise ValidationError({"correo": "ms-auth no aceptó el correo."})
        if not 200 <= r.status < 300:
            logger.error("ms-auth respondió %s", r.status)
            raise ServicioNoDisponible
        try:
            datos = json.loads(r.data) if r.data else {}
        except ValueError as exc:
            raise ServicioNoDisponible from exc
        if not isinstance(datos, dict):
            raise ServicioNoDisponible
        return r.status, datos


def _cuenta_en_conflicto(cuerpo: bytes) -> int | None:
    """`error.detalles.usuario_id` del 409 de `ms-auth`. Ante cualquier otra forma, `None`: sigue el 409."""
    try:
        datos = json.loads(cuerpo)
        usuario_id = datos["error"]["detalles"]["usuario_id"]
    except (ValueError, TypeError, KeyError):
        return None
    # bool es subclase de int: True no es un id.
    return usuario_id if type(usuario_id) is int and usuario_id > 0 else None


class CuentasSinConfigurar:
    """Sin `MS_AUTH_URL` no se crea ninguna cuenta: el alta responde 503 y no guarda nada."""

    def crear(self, correo: str) -> int:
        raise ServicioNoDisponible

    def activar(self, usuario_id: int) -> None:
        raise ServicioNoDisponible


_cliente: Cuentas | None = None


def cuentas() -> Cuentas:
    global _cliente
    if _cliente is None:
        if settings.MS_AUTH_URL and settings.INTERNAL_SERVICE_TOKEN:
            _cliente = CuentasHttp(
                settings.MS_AUTH_URL, settings.INTERNAL_SERVICE_TOKEN, settings.MS_AUTH_TIMEOUT_SECONDS
            )
        else:
            _cliente = CuentasSinConfigurar()
    return _cliente


def usar(cliente: Cuentas | None) -> None:
    """Para las pruebas: reemplaza el cliente. `None` vuelve a leerlo de settings."""
    global _cliente
    _cliente = cliente
