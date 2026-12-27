# Documentación del producto

La [arquitectura](microservices-architecture.md), los [requisitos del sistema](system-requirements.md) y el [modelo de datos objetivo](database-model.md) definen el destino del producto. Los endpoints y eventos implementados se documentan en los servicios y contratos correspondientes; un plan antiguo no sustituye un contrato publicado.

## Planificación

- [Plan de épicas e issues backend](epics-and-issues-roadmap.md): servicios, contratos e infraestructura de este repositorio.
- [Coordinación común de GitHub Projects e integración](project-coordination.md): Project de organización, contratos y dependencias de los tres repositorios.

## Equipo e integración

- [Arquitectura de microservicios](microservices-architecture.md): propiedad de servicios, infraestructura, fases y criterios de integración.
- [Contrato JWT](../contracts/jwt.md): emisión y validación de tokens entre servicios.
- [OpenAPI de autenticación](../contracts/auth.openapi.json): rutas `/api/v1/auth/*` alineadas con ese contrato. Todavía no están implementadas.

## Componentes backend

- El [README raíz](../README.md#iniciar-un-microservicio) explica cómo iniciar un microservicio y trabajar en su issue.
- [Plantilla de microservicio](../services/_plantilla/README.md)
- [ms-auditoria](../services/ms-auditoria/README.md)
- [ms-notificaciones](../services/ms-notificaciones/README.md)
- [ms-instituciones](../services/ms-instituciones/README.md)
- [ms-estudiantes](../services/ms-estudiantes/README.md)
- [ms-cuidadores](../services/ms-cuidadores/README.md)
- [ms-retiros](../services/ms-retiros/README.md)
