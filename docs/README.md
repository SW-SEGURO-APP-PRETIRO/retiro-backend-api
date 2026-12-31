# Documentación del producto

La [arquitectura](microservices-architecture.md), los [requisitos del sistema](system-requirements.md) y el [modelo de datos objetivo](database-model.md) definen el destino del producto. Los endpoints y eventos implementados se documentan en los servicios y contratos correspondientes; un plan antiguo no sustituye un contrato publicado.

## Planificación

- [Plan de épicas e issues backend](epics-and-issues-roadmap.md): servicios, contratos e infraestructura de este repositorio.
- [Coordinación común de GitHub Projects e integración](project-coordination.md): Project de organización, contratos y dependencias de los tres repositorios.

## Equipo e integración

- [Arquitectura de microservicios](microservices-architecture.md): propiedad de servicios, infraestructura, fases y criterios de integración.
- [Contratos congelados M0](../contracts/README.md) (`INT-2.1`): índice único de OpenAPI, JWT, WSS y eventos para web y móvil.
- [Contrato JWT](../contracts/jwt.md): emisión y validación de tokens entre servicios.
- [OpenAPI de autenticación](../contracts/auth.openapi.json): rutas `/api/v1/auth/*` alineadas con ese contrato. Las implementa `ms-auth`.

## Operación, infraestructura y despliegue

- [Despliegue reproducible, rotación de secretos y retiro de `src/`](deployment-and-secrets.md) (`BE-5.5`)
- [Inicialización de bases de datos (`sql-init`), redes internas y llaves](../sql-init/README.md) (`BE-5.1`, `BE-5.2`)
- [API Gateway Caddy (TLS 1.3, WSS, cabeceras y rate limiting)](../gateway/README.md) (`BE-5.3`)
- [Observabilidad (`/metrics`, Prometheus y Grafana)](../observability/README.md) (`BE-5.4`)

## Componentes backend

- El [README raíz](../README.md#iniciar-un-microservicio) explica cómo iniciar un microservicio y trabajar en su issue.
- [Plantilla de microservicio](../services/_plantilla/README.md)
- [ms-auth](../services/ms-auth/README.md)
- [ms-identidades](../services/ms-identidades/README.md)
- [ms-auditoria](../services/ms-auditoria/README.md)
- [ms-notificaciones](../services/ms-notificaciones/README.md)
- [ms-chat](../services/ms-chat/README.md)
- [ms-instituciones](../services/ms-instituciones/README.md)
- [ms-estudiantes](../services/ms-estudiantes/README.md)
- [ms-cuidadores](../services/ms-cuidadores/README.md)
- [ms-retiros](../services/ms-retiros/README.md)
