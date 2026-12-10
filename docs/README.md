# Documentación

Documentos vigentes del repositorio. El [README principal](../README.md) explica cómo instalar y ejecutar el monolito.

## Sistema actual

- [Modelo legado del monolito](database-model-monolith.md): referencia del esquema anterior para la migración.
- [Mapa de migración del monolito](monolith-migration-map.md): módulos, tablas, rutas, pruebas, acoplamientos y brechas frente al diseño objetivo.
- [Guía del monolito legado](team-guide.md): cómo ejecutar y mantener el monolito mientras se conserva como referencia; no es la asignación del trabajo de microservicios.
- [Plan de pruebas del bloque A](testing-block-a.md): autenticación, sesiones y permisos.
- [Postman](postman/README.md): colección y preparación de pruebas A+B.
- [Contrato JWT](../contracts/jwt.md): emisión, validación y claims entre componentes.

## Diseño objetivo

- [Requisitos del sistema](system-requirements.md): reglas funcionales, roles y controles de seguridad.
- [Modelo de datos objetivo](database-model.md): transición del esquema actual a las 21 tablas previstas para microservicios.
- [Arquitectura de microservicios](microservices-architecture.md): fuente rectora para la asignación del equipo (sección 6), cómo organizar el trabajo, contratos, fases y criterios de terminado (sección 7).
- [Plan de API y WebSockets](api-websocket-plan.md): endpoints y eventos propuestos para el monolito.

Los documentos de diseño objetivo describen una evolución; no implican que esos flujos ya estén implementados en el monolito.
