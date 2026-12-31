"""Pruebas de congelación de contratos M0: OpenAPI, JWT, WSS y eventos (INT-2.1, #51)."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_DIR = REPO_ROOT / "contracts"
CONTRACTS_README = CONTRACTS_DIR / "README.md"
CADDYFILE = REPO_ROOT / "gateway" / "Caddyfile"
EVENT_BUS = REPO_ROOT / "shared" / "event_bus.py"
SERVICES_DIR = REPO_ROOT / "services"

SERVICIOS_CONTRATO = {
    "ms-auth": ("auth.openapi.json", "/api/v1/auth"),
    "ms-identidades": ("openapi-ms-identidades.yaml", "/api/v1/identidades"),
    "ms-instituciones": ("openapi-ms-instituciones.yaml", "/api/v1/instituciones"),
    "ms-estudiantes": ("openapi-ms-estudiantes.yaml", "/api/v1/estudiantes"),
    "ms-cuidadores": ("openapi-ms-cuidadores.yaml", "/api/v1/cuidadores"),
    "ms-retiros": ("openapi-ms-retiros.yaml", "/api/v1/retiros"),
    "ms-notificaciones": ("openapi-ms-notificaciones.yaml", "/api/v1/notificaciones"),
    "ms-chat": ("openapi-ms-chat.yaml", "/api/v1/chat"),
    "ms-auditoria": ("openapi-ms-auditoria.yaml", "/api/v1/auditoria"),
}

COLAS_ESPERADAS = {
    "COLA_AUDITORIA": "audit.events",
    "COLA_NOTIFICACIONES": "notificaciones.eventos",
    "COLA_ALERTAS": "alertas.actividad_sospechosa",
    "COLA_REVOCACIONES_RETIROS": "retiros.revocaciones",
    "COLA_REVOCACIONES_AUTH": "auth.revocaciones",
}

EVENTOS_MINIMOS = {
    "auth.login",
    "auth.bloqueo",
    "auth.totp_invalido",
    "auth.recuperacion",
    "institucion.estado",
    "autorizacion.revocada",
    "cuenta.bloqueada",
    "membresia.desactivada",
    "retiro.confirmado",
    "pase.emitido",
    "qr.firma_invalida",
}


def _cargar_openapi(archivo: Path) -> dict:
    texto = archivo.read_text(encoding="utf-8")
    if archivo.suffix == ".json":
        return json.loads(texto)
    return yaml.safe_load(texto)


def _constantes_modulo(ruta: Path) -> dict[str, object]:
    """Extrae asignaciones de constantes simples sin importar dependencias de runtime (pika/django)."""
    arbol = ast.parse(ruta.read_text(encoding="utf-8"), filename=str(ruta))
    constantes: dict[str, object] = {}
    for nodo in arbol.body:
        if not isinstance(nodo, ast.Assign) or len(nodo.targets) != 1:
            continue
        objetivo = nodo.targets[0]
        if not isinstance(objetivo, ast.Name):
            continue
        valor = nodo.value
        if (
            isinstance(valor, ast.Call)
            and isinstance(valor.func, ast.Name)
            and valor.func.id == "frozenset"
            and len(valor.args) == 1
        ):
            constantes[objetivo.id] = frozenset(ast.literal_eval(valor.args[0]))
            continue
        try:
            constantes[objetivo.id] = ast.literal_eval(valor)
        except (ValueError, SyntaxError):
            continue
    return constantes


def test_los_9_servicios_publican_openapi_valido_y_alineado_con_caddy():
    servicios_en_repo = {
        p.parent.name for p in SERVICES_DIR.glob("*/manage.py") if p.parent.name != "_plantilla"
    }
    assert servicios_en_repo == set(SERVICIOS_CONTRATO), (
        f"Desalineación entre services/ ({sorted(servicios_en_repo)}) y catálogo M0"
    )

    caddy = CADDYFILE.read_text(encoding="utf-8")
    for servicio, (archivo_nombre, prefijo) in SERVICIOS_CONTRATO.items():
        ruta_archivo = CONTRACTS_DIR / archivo_nombre
        assert ruta_archivo.is_file(), f"Falta el contrato OpenAPI de {servicio}: {archivo_nombre}"
        doc = _cargar_openapi(ruta_archivo)
        assert str(doc.get("openapi", "")).startswith("3.0."), f"{archivo_nombre} no es OpenAPI 3.0.x"
        paths = doc.get("paths", {})
        assert paths, f"{archivo_nombre} no define rutas"

        rutas_api = [p for p in paths if p.startswith("/api/")]
        assert rutas_api, f"{archivo_nombre} debe exponer rutas bajo {prefijo}/"
        for ruta in rutas_api:
            assert ruta.startswith(f"{prefijo}/"), (
                f"Ruta {ruta} en {archivo_nombre} no pertenece al prefijo {prefijo}/"
            )
            assert "/api/v1/autenticacion/" not in ruta

        # Confirmar que Caddy enruta el prefijo y su /health.
        assert f"handle {prefijo}/*" in caddy, f"Caddy no enruta {prefijo}/*"
        assert f"import health_servicio {prefijo}/health" in caddy, (
            f"Caddy no expone {prefijo}/health"
        )


def test_indice_contratos_m0_referencia_todos_los_artefactos():
    texto = CONTRACTS_README.read_text(encoding="utf-8")
    for archivo_nombre, prefijo in SERVICIOS_CONTRATO.values():
        assert archivo_nombre in texto, f"contracts/README.md no lista {archivo_nombre}"
        assert prefijo in texto, f"contracts/README.md no documenta el prefijo {prefijo}"
    assert "jwt.md" in texto
    assert '{"evento": "auth", "token": "<access>"}' in texto
    assert "4001" in texto
    assert "oasdiff breaking" in texto


def test_contrato_wss_consistente_en_notificaciones_y_chat():
    consumidores = [
        SERVICES_DIR / "ms-notificaciones" / "core" / "consumers.py",
        SERVICES_DIR / "ms-chat" / "chat" / "consumers.py",
    ]
    for ruta in consumidores:
        codigo = ruta.read_text(encoding="utf-8")
        assert "from shared.jwt_plazos import ESPERA_WSS_SEGUNDOS" in codigo, (
            f"{ruta} debe usar ESPERA_WSS_SEGUNDOS desde shared.jwt_plazos"
        )
        assert re.search(r"\b4001\b", codigo), f"{ruta} debe cerrar con código 4001"
        assert '"auth.ok"' in codigo, f"{ruta} debe responder auth.ok al autenticar"


def test_contrato_eventos_rabbitmq_be44_congelado():
    constantes = _constantes_modulo(EVENT_BUS)
    for nombre, valor in COLAS_ESPERADAS.items():
        assert constantes.get(nombre) == valor, f"{nombre} debe ser {valor!r} en shared/event_bus.py"
    assert constantes.get("VERSION_EVENTO") == "1.0"
    assert constantes.get("MAX_REINTENTOS") == 3
    catalogo = constantes.get("CATALOGO_EVENTOS_MINIMO")
    assert isinstance(catalogo, frozenset)
    assert EVENTOS_MINIMOS <= catalogo, (
        f"Faltan eventos mínimos en CATALOGO_EVENTOS_MINIMO: {sorted(EVENTOS_MINIMOS - catalogo)}"
    )
