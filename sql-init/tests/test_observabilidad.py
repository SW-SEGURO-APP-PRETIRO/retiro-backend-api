"""Pruebas de observabilidad: /metrics en servicios, Prometheus, Grafana y overlay Compose (BE-5.4, #48)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"
PROMETHEUS_CONFIG_PATH = REPO_ROOT / "observability" / "prometheus" / "prometheus.yml"
GRAFANA_DS_PATH = REPO_ROOT / "observability" / "grafana" / "provisioning" / "datasources" / "prometheus.yml"
GRAFANA_DASH_PROV_PATH = REPO_ROOT / "observability" / "grafana" / "provisioning" / "dashboards" / "dashboards.yml"
GRAFANA_DASHBOARD_PATH = REPO_ROOT / "observability" / "grafana" / "dashboards" / "retiro-backend-overview.json"
OBSERVABILITY_COMPOSE_PATH = REPO_ROOT / "docker-compose.observability.yml"

EXPECTED_SERVICES = [
    "ms-auth",
    "ms-instituciones",
    "ms-identidades",
    "ms-estudiantes",
    "ms-cuidadores",
    "ms-retiros",
    "ms-notificaciones",
    "ms-chat",
    "ms-auditoria",
]


def _clean_env() -> dict[str, str]:
    prefixes = (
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
        "GRAFANA_",
        "PROMETHEUS_",
    )
    return {k: v for k, v in os.environ.items() if not k.startswith(prefixes)}


def test_prometheus_config_scrapea_los_9_microservicios():
    config = yaml.safe_load(PROMETHEUS_CONFIG_PATH.read_text(encoding="utf-8"))
    jobs = {job["job_name"]: job for job in config["scrape_configs"]}
    assert "retiro-microservices" in jobs
    ms_job = jobs["retiro-microservices"]
    assert ms_job["metrics_path"] == "/metrics"

    targets = {}
    for entry in ms_job["static_configs"]:
        svc = entry["labels"]["service"]
        targets[svc] = entry["targets"]

    for svc in EXPECTED_SERVICES:
        assert targets.get(svc) == [f"{svc}:8000"], f"Falta target Prometheus para {svc}"


def test_grafana_provisioning_y_tablero_base_validos():
    ds_cfg = yaml.safe_load(GRAFANA_DS_PATH.read_text(encoding="utf-8"))
    assert ds_cfg["datasources"][0]["type"] == "prometheus"
    assert ds_cfg["datasources"][0]["url"] == "http://prometheus:9090"
    assert ds_cfg["datasources"][0]["uid"] == "prometheus"

    prov_cfg = yaml.safe_load(GRAFANA_DASH_PROV_PATH.read_text(encoding="utf-8"))
    assert prov_cfg["providers"][0]["options"]["path"] == "/var/lib/grafana/dashboards"

    dashboard = json.loads(GRAFANA_DASHBOARD_PATH.read_text(encoding="utf-8"))
    assert dashboard["uid"] == "retiro-backend-overview"
    assert len(dashboard["panels"]) >= 5
    exprs = [t["expr"] for panel in dashboard["panels"] for t in panel.get("targets", [])]
    assert any("up{" in e for e in exprs)
    assert any("django_http_requests_total_by_method_total" in e for e in exprs)
    assert any("django_http_responses_total_by_status_total" in e for e in exprs)
    assert any("histogram_quantile(0.95" in e for e in exprs)


def test_compose_observabilidad_valido_loopback_y_fail_closed(tmp_path):
    res = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "docker-compose.yml",
            "-f",
            "docker-compose.observability.yml",
            "--env-file",
            str(ENV_EXAMPLE_PATH),
            "config",
        ],
        cwd=REPO_ROOT,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    parsed = yaml.safe_load(res.stdout)

    for svc_name in ("prometheus", "grafana"):
        svc = parsed["services"][svc_name]
        assert ":latest" not in svc["image"]
        assert "backend_internal" in svc["networks"]
        assert svc["ports"]
        for port in svc["ports"]:
            assert port["host_ip"] == "127.0.0.1", f"{svc_name} debe publicar solo en loopback"

    grafana = parsed["services"]["grafana"]
    assert grafana["environment"]["GF_AUTH_ANONYMOUS_ENABLED"] == "false"
    assert grafana["environment"]["GF_USERS_ALLOW_SIGN_UP"] == "false"

    # Fail-closed sin GRAFANA_ADMIN_PASSWORD.
    env_missing = tmp_path / ".env.no-grafana-pass"
    env_missing.write_text(
        "\n".join(
            line
            for line in ENV_EXAMPLE_PATH.read_text(encoding="utf-8").splitlines()
            if not line.startswith("GRAFANA_ADMIN_PASSWORD=")
        )
        + "\n",
        encoding="utf-8",
    )
    res_fail = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "docker-compose.yml",
            "-f",
            "docker-compose.observability.yml",
            "--env-file",
            str(env_missing),
            "config",
        ],
        cwd=REPO_ROOT,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_fail.returncode != 0
    assert "GRAFANA_ADMIN_PASSWORD" in res_fail.stderr


def test_todos_los_servicios_existentes_y_plantilla_exponen_metrics():
    services_dir = REPO_ROOT / "services"
    for manage_py in sorted(services_dir.glob("*/manage.py")):
        svc_dir = manage_py.parent
        reqs = (svc_dir / "requirements.txt").read_text(encoding="utf-8")
        urls = (svc_dir / "config" / "urls.py").read_text(encoding="utf-8")
        settings_txt = (svc_dir / "config" / "settings.py").read_text(encoding="utf-8")
        assert "django-prometheus" in reqs, f"{svc_dir.name} falta django-prometheus en requirements.txt"
        assert "rutas_metricas" in urls, f"{svc_dir.name} falta rutas_metricas() en config/urls.py"
        assert (
            "configurar_metricas" in settings_txt or "construir_configuracion_base" in settings_txt
        ), f"{svc_dir.name} falta configurar_metricas en config/settings.py"
