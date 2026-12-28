"""Pruebas de configuración y seguridad del gateway Caddy (BE-5.3, #47)."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CADDYFILE_PATH = REPO_ROOT / "gateway" / "Caddyfile"
GATEWAY_DOCKERFILE_PATH = REPO_ROOT / "gateway" / "Dockerfile"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"

EXPECTED_API_ROUTES = [
    ("/api/v1/auth/*", "ms-auth:8000"),
    ("/api/v1/instituciones/*", "ms-instituciones:8000"),
    ("/api/v1/identidades/*", "ms-identidades:8000"),
    ("/api/v1/estudiantes/*", "ms-estudiantes:8000"),
    ("/api/v1/cuidadores/*", "ms-cuidadores:8000"),
    ("/api/v1/retiros/*", "ms-retiros:8000"),
    ("/api/v1/notificaciones/*", "ms-notificaciones:8000"),
    ("/api/v1/chat/*", "ms-chat:8000"),
    ("/api/v1/auditoria/*", "ms-auditoria:8000"),
]

EXPECTED_WS_ROUTES = [
    ("/ws/notificaciones*", "ms-notificaciones:8000"),
    ("/ws/chat*", "ms-chat:8000"),
]


def _resolve_compose(extra_env: dict[str, str] | None = None) -> dict:
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            (
                "MSSQL_SA_PASSWORD",
                "DB_",
                "REDIS_",
                "RABBITMQ_",
                "MINIO_",
                "JWT_",
                "HMAC_",
                "FERNET_",
                "MS_",
                "INTERNAL_",
                "GATEWAY_",
                "SQLSERVER_",
            )
        )
    }
    if extra_env:
        clean_env.update(extra_env)
    res = subprocess.run(
        ["docker", "compose", "--env-file", str(ENV_EXAMPLE_PATH), "config"],
        cwd=REPO_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    return yaml.safe_load(res.stdout)


def test_gateway_dockerfile_compila_caddy_con_ratelimit_fijado():
    dockerfile = GATEWAY_DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert "FROM caddy:" in dockerfile
    assert "xcaddy build" in dockerfile
    assert "github.com/mholt/caddy-ratelimit@" in dockerfile
    assert ":latest" not in dockerfile


def test_caddyfile_termina_tls13_y_envia_cabeceras_de_seguridad():
    caddy = CADDYFILE_PATH.read_text(encoding="utf-8")
    assert "\r\n" not in caddy
    assert "protocols tls1.3" in caddy
    assert 'Strict-Transport-Security "max-age=31536000; includeSubDomains"' in caddy
    assert 'X-Content-Type-Options "nosniff"' in caddy
    assert 'X-Frame-Options "DENY"' in caddy
    assert 'Referrer-Policy "no-referrer"' in caddy
    assert "-Server" in caddy


def test_caddyfile_define_rate_limiting_contra_dos():
    caddy = CADDYFILE_PATH.read_text(encoding="utf-8")
    assert "order rate_limit before basic_auth" in caddy
    assert "rate_limit {" in caddy
    for zone in ("zone auth_zone", "zone api_zone", "zone ws_zone"):
        assert zone in caddy, f"Falta {zone} en gateway/Caddyfile"
    assert "max_size 6MB" in caddy


def test_caddyfile_bloquea_rutas_internas_y_metricas_desde_el_exterior():
    caddy = CADDYFILE_PATH.read_text(encoding="utf-8")
    assert "path_regexp ^(/api/v1/[^/]+/internos(/.*)?|/metrics(/.*)?)$" in caddy
    # El bloqueo debe ocurrir dentro de `route` y antes de cualquier import proxy_servicio o health_servicio.
    idx_sitio = caddy.index("{$GATEWAY_SITE_ADDRESS:localhost}")
    bloque_sitio = caddy[idx_sitio:]
    assert "route {" in bloque_sitio
    idx_bloqueo = bloque_sitio.index("@rutas_internas")
    idx_primer_proxy = bloque_sitio.index("import ")
    assert idx_bloqueo < idx_primer_proxy
    assert "403" in bloque_sitio[idx_bloqueo:idx_primer_proxy]


def test_caddyfile_enruta_los_9_microservicios_y_websockets():
    caddy = CADDYFILE_PATH.read_text(encoding="utf-8")
    for prefix, upstream in EXPECTED_API_ROUTES + EXPECTED_WS_ROUTES:
        pattern = rf"handle\s+{re.escape(prefix)}\s*\{{[^}}]*import\s+proxy_servicio\s+[^\n]*{re.escape(upstream)}"
        assert re.search(pattern, caddy, re.DOTALL), (
            f"Falta enrutamiento {prefix} -> {upstream} en gateway/Caddyfile"
        )
    for prefix, upstream in EXPECTED_API_ROUTES:
        health_path = prefix.removesuffix("*") + "health"
        assert re.search(
            rf"import\s+health_servicio\s+{re.escape(health_path)}\s+[^\n]*{re.escape(upstream)}",
            caddy,
        ), f"Falta ruta de salud {health_path} -> {upstream} en gateway/Caddyfile"


def test_compose_gateway_usa_build_local_healthcheck_y_redes_aisladas():
    parsed = _resolve_compose()
    gw = parsed["services"]["gateway"]
    assert set(gw["networks"].keys()) == {"edge", "backend_internal"}
    assert len(gw["ports"]) == 1
    assert gw["ports"][0]["host_ip"] == "127.0.0.1"
    assert gw["ports"][0]["published"] == "8443"
    assert gw["build"]["dockerfile"] == "Dockerfile"
    assert Path(gw["build"]["context"]).name == "gateway"
    assert "healthcheck" in gw
    assert "https://localhost/health" in " ".join(gw["healthcheck"]["test"])


def test_compose_gateway_permite_exponer_en_produccion_con_gateway_bind_address():
    parsed = _resolve_compose({"GATEWAY_BIND_ADDRESS": "0.0.0.0", "GATEWAY_HOST_PORT": "443"})
    gw = parsed["services"]["gateway"]
    assert len(gw["ports"]) == 1
    assert gw["ports"][0]["host_ip"] == "0.0.0.0"
    assert gw["ports"][0]["published"] == "443"
    assert gw["ports"][0]["target"] == 443
