# Plan de épicas e issues — Backend

## Alcance

Este documento contiene solo el trabajo que pertenece a `retiro-backend-api`: microservicios, contratos, datos e infraestructura backend. Los criterios vigentes, cuando este resumen y `PLAN_ISSUES.md` difieran, son los de [PLAN_ISSUES.md](PLAN_ISSUES.md). Los códigos `BE-*` identifican issues propuestos, no números de GitHub. Los issues existentes [#5–#9](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues) se conservan como padres; las subtareas todavía no se han creado. `Responsable` significa asignado sugerido (`assignee`), no autor confirmado.

La propiedad de servicios y responsables sigue la [matriz de arquitectura](microservices-architecture.md#6-distribución-de-roles-y-responsabilidades-del-equipo). La coordinación común de GitHub Projects e integración de los tres repositorios está en el [plan compartido](project-coordination.md).

## Etiquetas propuestas para este repositorio

| Etiqueta | Uso |
|---|---|
| `type:epic` | Issue padre/épica |
| `type:feature` | Entrega funcional de un servicio |
| `type:integration` | Contratos o conexión entre servicios |
| `type:test` | Pruebas |
| `type:infra` | Infraestructura, CI/CD y entorno |
| `area:backend` | APIs, microservicios y datos backend |
| `security` | Control o requisito de seguridad |

Las etiquetas genéricas existentes `enhancement` y `documentation` pueden añadirse si aplican. No crear etiquetas de área para web o móvil en este repositorio; las propuestas transversales están definidas en el [plan compartido](project-coordination.md).

## Épica BE-1 — Identidad, autenticación e instituciones

**Padres:** [#6 `ms-auth` y `ms-retiros`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/6), [#8 `ms-instituciones` y `ms-estudiantes`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/8), [#9 `ms-identidades` y `ms-cuidadores`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/9).
**Etiquetas de épica:** `type:epic`, `area:backend`, `security`.

- **BE-1.1 — Acordar contrato de identidad, roles y JWT.** Responsable: Katiuska Lita (`@alison2704`), revisión de Claudio (`@Claudio-Oumar`) y Eduardo (`@A-PerfectStranger`). Etiquetas: `type:integration`, `area:backend`, `security`. Criterios: claims, membresía, tenant, expiración, errores y reglas de compatibilidad documentados; contrato JWT actualizado antes de integrar clientes.
- **BE-1.2 — Implementar autenticación y recuperación (`ms-auth`).** Responsable: `@alison2704`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: Argon2id, bloqueo por intentos, 2FA TOTP obligatorio, respuestas anti-enumeración, recuperación de un solo uso y cambio obligatorio de contraseña temporal.
- **BE-1.3 — Emitir y verificar JWT RS256.** Responsable: `@alison2704`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: claves fuera del repositorio/BD, emisor definido, validación local en servicios consumidores y claims vinculados a la identidad verificada.
- **BE-1.4 — Implementar perfiles y membresías RBAC (`ms-identidades`).** Responsable: Claudio Peñaherrera (`@Claudio-Oumar`). Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: separar credencial, perfil civil y membresía; roles cerrados; aislamiento por institución y referencias externas por ID.
- **BE-1.5 — Implementar postulación y aprobación de institución (`ms-instituciones`).** Responsable: Eduardo Arcos (`@A-PerfectStranger`). Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: postulación y cuenta escolar pendientes hasta aprobación explícita; rechazo con motivo, activación con las credenciales definidas y eventos auditables.
- **BE-1.6 — Implementar cursos, horarios, puertas y zona horaria.** Responsable: `@A-PerfectStranger`. Etiquetas: `type:feature`, `area:backend`. Criterios: estados activos/inactivos, relaciones puerta/guardia y zona horaria por institución con `America/Guayaquil` inicial.
- **BE-1.7 — Publicar OpenAPI y probar autorización del dominio.** Responsable: dueños de `ms-auth`, `ms-identidades` y `ms-instituciones`. Etiquetas: `type:test`, `area:backend`, `security`. Criterios: contratos solo de rutas reales; pruebas de 2FA, rol, tenant, estados y errores.

## Épica BE-2 — Estudiantes, representantes y cuidadores

**Padres:** [#8](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/8) y [#9](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/9).
**Etiquetas de épica:** `type:epic`, `area:backend`, `security`.

- **BE-2.1 — Implementar padrón estudiantil (`ms-estudiantes`).** Responsable: `@A-PerfectStranger`. Etiquetas: `type:feature`, `area:backend`. Criterios: altas, actualización, activación/desactivación, curso, fecha de nacimiento, horario especial y autorización institucional.
- **BE-2.2 — Implementar relaciones padre-estudiante.** Responsable: `@A-PerfectStranger`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: vínculos legales verificables; el padre solo puede consultar estudiantes vinculados en su institución.
- **BE-2.3 — Validar y almacenar fotos de estudiante.** Responsable: `@A-PerfectStranger`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: extensión, MIME, cabecera y límite de 5 MB; reprocesamiento, cifrado en Object Storage y eliminación al inactivar.
- **BE-2.4 — Implementar cuidadores fijos y temporales (`ms-cuidadores`).** Responsable: Claudio (`@Claudio-Oumar`). Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: el fijo tiene cuenta tras aprobación y contraseña temporal; el temporal no tiene cuenta, perfil ni correo y guarda solo los datos requeridos.
- **BE-2.5 — Implementar ciclo de vida de autorizaciones.** Responsable: `@Claudio-Oumar`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: solicitar, aprobar, rechazar y revocar por estudiante; solo cinco aprobadas y vigentes por estudiante; pendientes no ocupan cupo; reautenticación para acciones sensibles.
- **BE-2.6 — Implementar bloqueos y ciclo de vida de foto temporal.** Responsable: `@Claudio-Oumar`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: una persona bloqueada no puede retirar; foto cifrada retenida mientras exista autorización pendiente/vigente y borrada cuando ya no corresponda conservarla.
- **BE-2.7 — Probar reglas cruzadas de estudiante, membresía y cuidador.** Responsables: `@A-PerfectStranger` y `@Claudio-Oumar` en sus dominios. Etiquetas: `type:test`, `area:backend`, `security`. Criterios: pruebas de límites, estados, autorización por tenant y accesos denegados.

## Épica BE-3 — Pases QR y operación de retiro

**Padre:** [#6](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/6).
**Responsable primario:** Katiuska Lita (`@alison2704`) para `ms-retiros`; dependencias con Claudio (`@Claudio-Oumar`) para autorizaciones y Eduardo (`@A-PerfectStranger`) para estudiantes/puertas.
**Etiquetas:** `type:epic`, `area:backend`, `security`.

- **BE-3.1 — Crear pases estáticos temporales y dinámicos de padre y fijo.** Responsable: `@alison2704`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: token opaco; el dinámico rota cada 30 segundos y la salida normal se puede abrir hasta la salida más la holgura, que es su vencimiento; la salida anticipada dura los minutos que configuró el plantel y solo se genera antes de la salida normal; el estático temporal vale cada día del rango hasta la salida más la holgura.
- **BE-3.2 — Implementar consumo por día y protección anti-replay.** Responsable: `@alison2704`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: el primer escaneo válido consume ese día; el estático vuelve a servir al día siguiente; puerta equivocada no consume; tres inválidos en 10 minutos en la misma puerta alertan al colegio y cinco también al administrador del sistema.
- **BE-3.3 — Implementar pases grupales y revocación.** Responsable: `@alison2704`, coordinación con `@Claudio-Oumar`. Etiquetas: `type:integration`, `area:backend`, `security`. Criterios: agrupar hermanos solo con la misma hora de salida; revocar una autorización invalida el QR completo y permite emitir uno nuevo con autorizaciones aún válidas.
- **BE-3.4 — Implementar validación de puerta y entrega parcial.** Responsable: `@alison2704`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: verificar autorización, bloqueo, estado del estudiante, puerta y horario vía contratos; permitir registrar por separado hijos entregados y pendientes.
- **BE-3.5 — Registrar retiro y evidencia como operación atómica.** Responsable: `@alison2704`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: unicidad por estudiante/pase y estudiante/fecha local; cifrado Fernet; evidencia visible solo al padre vinculado y Administrador Escolar; retención predeterminada de 90 días.
- **BE-3.6 — Publicar evento `retiro.confirmado` e integrar fallos resilientes.** Responsable: `@alison2704`; coordinación con Evelin (`@EveRocha11`). Etiquetas: `type:integration`, `area:backend`. Criterios: idempotencia, reintentos y contrato versionado; comportamiento definido ante caída de dependencias/circuit breaker.
- **BE-3.7 — Probar reglas completas de QR y retiro.** Responsable: `@alison2704`. Etiquetas: `type:test`, `area:backend`, `security`. Criterios: expirado, replay, revocación, pase grupal, entrega parcial, día local, puerta errónea y error en almacenamiento.

## Épica BE-4 — Auditoría, notificaciones y chat

**Padres:** [#7](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/7) para auditoría/notificaciones y [#5](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/5) para chat.
**Responsables:** Evelin Rocha (`@EveRocha11`) para auditoría/notificaciones; Génesis Vásconez (`@GenesisDaena`) para chat.
**Etiquetas:** `type:epic`, `area:backend`.

- **BE-4.1 — Completar bitácora append-only/hash-chain (`ms-auditoria`).** Responsable: `@EveRocha11`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: SHA-256 encadenado, eventos exitosos y fallidos sanitizados, detección de alteración y lectura sin capacidad de editar/borrar.
- **BE-4.2 — Separar vistas de auditoría escolar y técnica global.** Responsable: `@EveRocha11`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: Administrador Escolar ve solo operaciones de su institución; Administrador del Sistema ve eventos técnicos/alertas globales, no operaciones de retiro.
- **BE-4.3 — Completar notificaciones de dominio y FCM (`ms-notificaciones`).** Responsable: `@EveRocha11`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: evento consumido idempotentemente, historial según esquema aprobado y push sin nombres ni datos sensibles de menores.
- **BE-4.4 — Publicar contrato versionado de eventos.** Responsable: `@EveRocha11` como coordinadora de consumidores, productores como coautores. Etiquetas: `type:integration`, `area:backend`. Criterios: productor/consumidor, versión, identificador idempotente, payload, reintentos y fallos documentados.
- **BE-4.5 — Implementar salas, mensajes, participantes y presencia (`ms-chat`).** Responsable: `@GenesisDaena`. Etiquetas: `type:feature`, `area:backend`, `security`. Criterios: Django Channels/WSS con JWT en el primer mensaje JSON, sin token en la URL, cierre `4001` a los 5 segundos, aislamiento por institución, sanitización contra XSS, retención definida y solo tablas aprobadas.
- **BE-4.6 — Extraer chat desde notificaciones y validar transición.** Responsable: `@GenesisDaena`; coordinación con `@EveRocha11`. Etiquetas: `type:integration`, `area:backend`. Criterios: `ms-notificaciones` conserva FCM/historial de notificaciones, `ms-chat` toma salas/mensajes/WSS y no se elimina legado hasta superar pruebas integradas.
- **BE-4.7 — Probar consumidores RabbitMQ, auditoría, FCM y WSS.** Responsables: `@EveRocha11` y `@GenesisDaena`, cada uno en su servicio. Etiquetas: `type:test`, `area:backend`, `security`. Criterios: mensajes duplicados, reintentos, payload sanitizado, separación tenant y reconexión autorizada.

## Épica BE-5 — Plataforma, gateway y CI

**Repositorio:** backend. **Coordinación propuesta:** Eduardo (`@A-PerfectStranger`) con revisión de los cinco responsables backend; la coordinación no modifica la propiedad de cada servicio.
**Etiquetas:** `type:epic`, `area:backend`, `type:infra`.

- **BE-5.1 — Preparar Compose y nueve bases aisladas.** Responsable coordinador: `@A-PerfectStranger`; revisión de todos los responsables backend. Etiquetas: `type:infra`, `area:backend`, `security`. Criterios: SQL Server, usuarios confinados, servicios y health checks; sin secretos versionados.
- **BE-5.2 — Configurar Redis, RabbitMQ y Object Storage.** Responsable coordinador: `@A-PerfectStranger`; consumidores/productores validan sus dependencias. Etiquetas: `type:infra`, `area:backend`, `security`. Criterios: redes internas, configuración reproducible y credenciales por entorno.
- **BE-5.3 — Configurar Caddy y rutas del Gateway.** Responsable coordinador: `@A-PerfectStranger`; revisión de servicios. Etiquetas: `type:infra`, `area:backend`, `security`. Criterios: único punto de entrada, TLS 1.3, HSTS, cabeceras, rate limiting, rutas HTTPS/WSS.
- **BE-5.4 — Automatizar pruebas y build backend.** Responsables: Eduardo para coordinación y cada propietario para pruebas de su servicio. Etiquetas: `type:infra`, `type:test`, `area:backend`. Criterios: pytest, validación de migraciones/configuración y build; checks requeridos solo una vez configurados.
- **BE-5.5 — Documentar despliegue y manejo de secretos.** Responsable coordinador: `@A-PerfectStranger`, revisión compartida. Etiquetas: `type:infra`, `documentation`, `security`. Criterios: `.env.example` no contiene secretos reales; describe arranque, health checks, rotación y configuración por entorno.
