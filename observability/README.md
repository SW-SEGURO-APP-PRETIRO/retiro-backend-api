# Observabilidad (`BE-5.4`, `#48`)

Cada microservicio Django instrumenta sus peticiones HTTP mediante `django-prometheus` (`shared/metricas.py`) y expone `/metrics` en formato Prometheus dentro de la red interna `backend_internal` (el gateway Caddy bloquea `/metrics*` con `403`).

## Levantar Prometheus y Grafana en local

1. Asegúrate de tener `GRAFANA_ADMIN_PASSWORD` configurado en tu `.env` (partiendo de `.env.example`).
2. Inicia la pila principal junto con el overlay de observabilidad:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
```

- **Prometheus:** `http://127.0.0.1:${PROMETHEUS_HOST_PORT:-9090}` (solo loopback).
- **Grafana:** `http://127.0.0.1:${GRAFANA_HOST_PORT:-3000}` (solo loopback; inicia sesión con `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`).

Grafana aprovisiona automáticamente la fuente de datos `Prometheus` y el tablero **Retiro Escolar Seguro - Microservicios Backend** (disponibilidad `up`, peticiones/s, tasas 4xx/5xx, latencia HTTP P95, excepciones y memoria RSS de los 9 microservicios).

## Nuevos microservicios

Al copiar `services/_plantilla/`, `django-prometheus`, `configurar_metricas(INSTALLED_APPS, MIDDLEWARE)` y `*rutas_metricas()` ya vienen configurados. Prometheus ya incluye en `observability/prometheus/prometheus.yml` los 9 targets (`ms-auth`, `ms-instituciones`, `ms-identidades`, `ms-estudiantes`, `ms-cuidadores`, `ms-retiros`, `ms-notificaciones`, `ms-chat`, `ms-auditoria`).
