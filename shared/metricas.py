"""Integración compartida de métricas Prometheus (`/metrics`) para microservicios Django (BE-5.4, #48)."""
from __future__ import annotations

from django.urls import path
from django_prometheus import exports

PROMETHEUS_APP = "django_prometheus"
PROMETHEUS_BEFORE_MIDDLEWARE = "django_prometheus.middleware.PrometheusBeforeMiddleware"
PROMETHEUS_AFTER_MIDDLEWARE = "django_prometheus.middleware.PrometheusAfterMiddleware"


def configurar_metricas(installed_apps: list[str], middleware: list[str]) -> None:
    """Registra `django_prometheus` y sus middlewares envolviendo la pila existente (idempotente)."""
    if PROMETHEUS_APP not in installed_apps:
        installed_apps.append(PROMETHEUS_APP)
    if PROMETHEUS_BEFORE_MIDDLEWARE not in middleware:
        middleware.insert(0, PROMETHEUS_BEFORE_MIDDLEWARE)
    if PROMETHEUS_AFTER_MIDDLEWARE not in middleware:
        middleware.append(PROMETHEUS_AFTER_MIDDLEWARE)


def rutas_metricas() -> list:
    """Expone `/metrics` para scraping interno desde Prometheus (bloqueado en el gateway Caddy)."""
    return [path("metrics", exports.ExportToDjangoView, name="prometheus-django-metrics")]
