# Coordinación común de GitHub Projects e integración

## Alcance compartido

Este documento contiene solo lo común a los tres repositorios: tablero de seguimiento, contratos entre clientes/backend, dependencias, entregas coordinadas y pruebas de extremo a extremo. El desglose de issues propios está separado en:

- [Plan backend](epics-and-issues-roadmap.md)
- Plan web: `retiro-admin-web/docs/epics-and-issues-roadmap.md`
- Plan móvil: `retiro-mobile-app/docs/epics-and-issues-roadmap.md`

Los dos planes de cliente enlazan este documento como fuente común para Projects e integración.

## Organización y GitHub Project

La arquitectura establece que `SW-SEGURO-APP-PRETIRO` ya es la organización de GitHub que contiene los tres repositorios. No hay que crear una organización anidada: se propone crear **un GitHub Project de organización dentro de `SW-SEGURO-APP-PRETIRO`**, y agregarle los issues de:

- [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api)
- [`retiro-admin-web`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web)
- [`retiro-mobile-app`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app)

La creación y configuración del Project quedan pendientes de la persona que tenga permisos de organización; este plan no crea ni modifica recursos GitHub.

### Épica común INT-1 — Tablero y seguimiento

**Responsable sugerido:** mantenedor/a con permisos en la organización, por confirmar. **Etiquetas:** `type:epic`, `area:cross-repo`.

- **INT-1.1 — Crear el GitHub Project de organización.** Configurar vistas por estado, repositorio/área y milestone.
- **INT-1.2 — Vincular issues existentes y sus issues hijos.** Añadir como épicas/padres backend #5–#9, web #1 y móvil #1. Crear cada subtarea en el repositorio dueño del código y enlazar explícitamente sus dependencias; los IDs `BE-*`, `WEB-*` y `APP-*` de los planes son referencias de planificación, no números de issue.
- **INT-1.3 — Configurar campos de seguimiento.** Campos mínimos: `Status`, `Priority`, `Repository`, `Owner` y `Milestone`. Usar `Owner` como responsable de trabajo acordado; mantener `assignee` del issue como asignación técnica.
- **INT-1.4 — Acordar milestones y prioridades.** Propuesta sin fechas hasta estimación del equipo: M0 contratos/modelo; M1 backend operativo; M2 integración de dominios; M3 clientes por flujo; M4 E2E y release.

### Etiquetas compartidas propuestas

Cada repositorio debe crear/usar las etiquetas que le correspondan; una etiqueta de área no reemplaza la asignación del issue al repositorio propietario.

| Etiqueta | Uso |
|---|---|
| `type:epic` | Épica/issue padre |
| `type:feature` | Función |
| `type:integration` | Integración |
| `type:test` | Pruebas |
| `type:infra` | Infraestructura/CI |
| `area:backend` | Servicios y contratos backend |
| `area:web` | SPA administrativa |
| `area:mobile` | Aplicación Flutter |
| `area:cross-repo` | Coordinación que requiere más de un repositorio |
| `security` | Requisito o control de seguridad |

Las etiquetas genéricas GitHub `enhancement` y `documentation` pueden usarse adicionalmente cuando apliquen. No etiquetar el issue web/móvil `area:backend` por el hecho de consumir una API.

## Épica común INT-2 — Contratos y dependencias de integración

**Coordinación propuesta:** Eduardo Arcos (`@A-PerfectStranger`) según su responsabilidad documentada de apoyar integración/seguridad. Cada repositorio mantiene un issue local para el trabajo que le pertenece. **Etiquetas:** `type:epic`, `area:cross-repo`.

- **INT-2.1 — Acordar y publicar contratos OpenAPI y JWT.** Responsable coordinador: `@A-PerfectStranger`; Katiuska (`@alison2704`) mantiene la propiedad emisora de JWT y cada dueño de servicio la de sus rutas. Criterios: rutas reales, roles/permisos, claims, payloads, errores, paginación y compatibilidad documentados; los clientes no inventan endpoints.
- **INT-2.2 — Versionar eventos RabbitMQ.** Responsable: Evelin (`@EveRocha11`) como coordinadora de consumidores, con los productores como coautores. Criterios: versión, productor/consumidor, identificador idempotente, payload, institución/actor, reintentos y comportamiento ante fallos.
- **INT-2.3 — Desbloquear integración de WSS.** Responsables: Génesis (`@GenesisDaena`) para `ms-chat` y responsables de clientes afectados. `ms-notificaciones` ya valida el JWT en el primer mensaje `{"evento":"auth","access_token":"..."}`, antes de unirse a grupos o iniciar presencia, sin token en URL; el plazo es de 5 segundos y el cierre por fallo usa código `4001`. Criterios pendientes: validar el endpoint publicado a través del Gateway y conservar este contrato al extraer chat o acordar el cambio antes de implementarlo en clientes.
- **INT-2.4 — Acordar compatibilidad de versiones y releases.** Participan responsables backend, Christian (`@ChristianPuchaicela`) y Esteban (`@estebanda2k1`). Criterios: registrar qué versión OpenAPI/eventos consume cada cliente; desplegar backend compatible antes de liberar clientes dependientes.

## Épica común INT-3 — Pruebas end-to-end y release

**Coordinación propuesta:** `@A-PerfectStranger`; cada responsable ejecuta y corrige pruebas en su propio repositorio. **Etiquetas:** `type:epic`, `area:cross-repo`.

- **INT-3.1 — Ejecutar flujo E2E a través del Gateway.** Criterios: postular/aprobar institución, autenticar, crear/vincular estudiante, autorizar cuidador, emitir/validar QR, registrar retiro, publicar auditoría y notificación; probar rechazo y aislamiento entre instituciones.
- **INT-3.2 — Probar fallos de dependencias y eventos.** Criterios: RabbitMQ/reintentos/idempotencia, Redis/QR consumido, almacenamiento de evidencia, desconexión WSS, pérdida de red cliente y errores sin respuesta de éxito falsa.
- **INT-3.3 — Ensayar release coordinado y reversión.** Criterios: builds y tests de cada repo, HTTPS/WSS, logs sanitizados, versiones anotadas, health checks y procedimiento de reversión.

## Orden sugerido y límites de propiedad

1. **M0 — Contratos y modelo:** resolver IDs, roles, claims, errores, OpenAPI, eventos y discrepancias del modelo antes de depender de ellos.
2. **M1 — Backend:** autenticación/identidades e instituciones/estudiantes pueden avanzar en paralelo; luego cuidadores y sus contratos.
3. **M2 — Integración de dominios:** retiro depende de autorización, estudiantes y puertas. `ms-notificaciones` y `ms-auditoria` consumen eventos; `ms-chat` se separa de notificaciones con corte probado.
4. **M3 — Clientes:** web desarrolla pantallas administrativas; móvil desarrolla flujos de Padre, Guardia y Cuidador Fijo. Se permiten mocks de desarrollo claramente marcados, pero no cuentan como integración.
5. **M4 — E2E/release:** levantar los tres repositorios; clientes acceden solo al Gateway; bases permanecen aisladas; probar privacidad, HTTPS/WSS, permisos y recuperación.

- Backend posee reglas de negocio, persistencia, emisión/validación de JWT y QR, OpenAPI y eventos.
- Web posee solo la SPA administrativa; móvil posee la aplicación operativa. Ningún cliente consulta directamente microservicios, bases, Redis o RabbitMQ.
- `ms-notificaciones` posee historial/despacho FCM; `ms-chat` posee salas/mensajes/presencia/WSS.
- Los cambios de contrato requieren revisión de backend y de cada cliente afectado. Crear issues de implementación separados en cada repositorio y enlazarlos desde el Project; no mover código/propiedad al issue cross-repo.
- Los tres repositorios trabajan con ramas y PRs hacia `main`, sin commits directos a `main`; activar checks requeridos cuando los workflows estén configurados.
