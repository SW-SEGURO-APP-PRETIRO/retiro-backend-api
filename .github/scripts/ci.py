"""Decide qué servicios revisa el CI y resume el resultado de sus jobs.

Uso:
  ci.py detectar   lee de stdin los archivos cambiados; con --todos los ignora
  ci.py resultado  lee NEEDS (toJSON(needs)) y EVENTO; sale con 1 si algo falló
"""
import json
import os
import re
import sys
from pathlib import Path

PLANTILLA = "_plantilla"
# Un cambio aquí puede afectar a cualquier servicio.
DEL_CI = (".github/workflows/ci.yml", ".github/scripts/")
OBLIGATORIOS = ("detectar", "contrato", "shared", "infra", "bandit", "secretos")


def servicios_existentes(raiz: Path) -> list[str]:
    return sorted(p.parent.name for p in raiz.glob("services/*/manage.py") if p.parent.name != PLANTILLA)


def detectar(cambiados: list[str], existentes: list[str]) -> tuple[list[str], list[str]]:
    """Devuelve (servicios por probar, servicios cuya imagen se construye)."""
    probar, construir = set(), set()
    for ruta in cambiados:
        if ruta.startswith(DEL_CI):
            return existentes, existentes
        if ruta == ".dockerignore":
            construir.update(existentes)
        elif ruta.endswith(".md"):
            continue
        elif ruta.startswith("shared/"):
            probar.update(existentes)
        elif m := re.fullmatch(r"contracts/openapi-(.+)\.yaml", ruta):
            probar.add(m[1])
        elif m := re.match(r"services/([^/]+)/(.+)", ruta):
            probar.add(m[1])
            if m[2] in ("Dockerfile", "requirements.txt"):
                construir.add(m[1])
    # Un servicio borrado aparece en los cambios, pero ya no hay nada que revisar.
    return [s for s in existentes if s in probar], [s for s in existentes if s in construir]


def problemas(needs: dict, evento: str) -> list[str]:
    """Jobs que impiden fusionar. Un job omitido solo vale si no había nada que revisar."""
    salidas = needs.get("detectar", {}).get("outputs", {})
    omitibles = {
        "servicio": salidas.get("servicios") == "[]",
        "imagen": salidas.get("imagenes") == "[]",
        "dependencias": evento != "pull_request",
    }
    malos = []
    for job in (*OBLIGATORIOS, *omitibles):
        resultado = needs.get(job, {}).get("result", "ausente")
        if resultado == "success" or (resultado == "skipped" and omitibles.get(job)):
            continue
        malos.append(f"{job}: {resultado}")
    return malos


def main(args: list[str]) -> int:
    if args[:1] == ["detectar"]:
        existentes = servicios_existentes(Path.cwd())
        if "--todos" in args:
            probar = construir = existentes
        else:
            probar, construir = detectar(sys.stdin.read().splitlines(), existentes)
        print(f"servicios={json.dumps(probar)}")
        print(f"imagenes={json.dumps(construir)}")
        return 0
    if args == ["resultado"]:
        malos = problemas(json.loads(os.environ["NEEDS"]), os.environ["EVENTO"])
        for malo in malos:
            print(f"::error::{malo}")
        print("No se puede fusionar." if malos else "Todo en orden.")
        return 1 if malos else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
