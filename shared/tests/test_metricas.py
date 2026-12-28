"""Pruebas unitarias para el módulo compartido de métricas Prometheus (BE-5.4, #48)."""
from shared.metricas import (
    PROMETHEUS_AFTER_MIDDLEWARE,
    PROMETHEUS_APP,
    PROMETHEUS_BEFORE_MIDDLEWARE,
    configurar_metricas,
    rutas_metricas,
)


def test_configurar_metricas_envuelve_middleware_y_es_idempotente():
    apps = ["rest_framework", "core"]
    middleware = [
        "django.middleware.security.SecurityMiddleware",
        "django.middleware.common.CommonMiddleware",
    ]

    configurar_metricas(apps, middleware)
    assert PROMETHEUS_APP in apps
    assert middleware[0] == PROMETHEUS_BEFORE_MIDDLEWARE
    assert middleware[-1] == PROMETHEUS_AFTER_MIDDLEWARE

    apps_antes = list(apps)
    middleware_antes = list(middleware)
    configurar_metricas(apps, middleware)
    assert apps == apps_antes
    assert middleware == middleware_antes


def test_rutas_metricas_expone_endpoint_metrics():
    rutas = rutas_metricas()
    assert len(rutas) == 1
    assert str(rutas[0].pattern) == "metrics"
    assert rutas[0].name == "prometheus-django-metrics"
