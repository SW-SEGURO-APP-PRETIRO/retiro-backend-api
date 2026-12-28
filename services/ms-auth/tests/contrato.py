"""Compara lo que responde `ms-auth` con contracts/auth.openapi.json."""
import json
import re
from pathlib import Path

from jsonschema import Draft4Validator, FormatChecker

RUTA = "/api/v1/auth/"
CONTRATO = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts" / "auth.openapi.json").read_text(encoding="utf-8")
)


def _sin_nullable(nodo):
    """`nullable` es de OpenAPI 3.0 y JSON Schema no lo conoce."""
    if isinstance(nodo, list):
        return [_sin_nullable(n) for n in nodo]
    if not isinstance(nodo, dict):
        return nodo
    limpio = {clave: _sin_nullable(valor) for clave, valor in nodo.items() if clave != "nullable"}
    return {"anyOf": [limpio, {"type": "null"}]} if nodo.get("nullable") is True else limpio


ESQUEMAS = _sin_nullable(CONTRATO["components"]["schemas"])


def resolver(nodo: dict) -> dict:
    if "$ref" not in nodo:
        return nodo
    destino = CONTRATO
    for parte in nodo["$ref"].removeprefix("#/").split("/"):
        destino = destino[parte]
    return destino


def operacion(metodo: str, ruta: str) -> dict | None:
    for plantilla, metodos in CONTRATO["paths"].items():
        if re.fullmatch(re.sub(r"\{\w+\}", r"[^/]+", plantilla), ruta):
            return metodos.get(metodo.lower())
    return None


def esquema_del_cuerpo(op: dict) -> dict:
    return resolver(op["requestBody"]["content"]["application/json"]["schema"])


def diferencias(metodo: str, ruta: str, respuesta) -> list[str]:
    """Vacía si la respuesta cumple. Las rutas internas no son parte del contrato público."""
    if not ruta.startswith(RUTA) or ruta.startswith(f"{RUTA}internos/") or respuesta.status_code == 405:
        return []
    op = operacion(metodo, ruta)
    if op is None:
        return [f"{metodo} {ruta} no está en el contrato"]
    definida = op["responses"].get(str(respuesta.status_code))
    if definida is None:
        return [f"{metodo} {ruta} respondió {respuesta.status_code}, que no está en el contrato"]
    esquema = _sin_nullable(resolver(definida)["content"]["application/json"]["schema"])
    validador = Draft4Validator({**esquema, "components": {"schemas": ESQUEMAS}}, format_checker=FormatChecker())
    # Solo el lugar y la regla: el mensaje completo citaría tokens o secretos en el log del CI.
    return [
        f"{metodo} {ruta} {respuesta.status_code}: {'/'.join(map(str, e.absolute_path)) or 'cuerpo'} incumple {e.validator}"
        for e in validador.iter_errors(respuesta.json())
    ]
