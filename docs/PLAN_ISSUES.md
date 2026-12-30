# PLAN_ISSUES.md — Plan Consolidado de Épicas e Issues por Repositorio y Área

> **Estado:** Subtareas creadas, con padre, dependencias y lugar en el [Project de la organización](https://github.com/orgs/SW-SEGURO-APP-PRETIRO/projects/1). No se partieron las filas: cada ID de este plan es un issue.
> **Organización GitHub:** `SW-SEGURO-APP-PRETIRO` (`retiro-backend-api`, `retiro-admin-web`, `retiro-mobile-app`).
> **Fuentes consolidadas:** `docs/system-requirements.md`, `docs/microservices-architecture.md`, `docs/database-model.md` (modelo oficial de **25 tablas en 9 microservicios**), `contracts/jwt.md`, `docs/project-coordination.md` y roadmaps de cada repositorio.

---

## 0. Resumen de propiedad, issues padre existentes y etiquetas

| Repositorio | Issues padre existentes | Áreas / Responsables sugeridos |
|---|---|---|
| `retiro-backend-api` | `#5` (`ms-chat`), `#6` (`ms-auth`, `ms-retiros`), `#7` (`ms-auditoria`, `ms-notificaciones`), `#8` (`ms-instituciones`, `ms-estudiantes`), `#9` (`ms-identidades`, `ms-cuidadores`) | Katiuska Lita (`@alison2704`), Eduardo Arcos (`@A-PerfectStranger`), Claudio Peñaherrera (`@Claudio-Oumar`), Evelin Rocha (`@EveRocha11`), Génesis Vásconez (`@GenesisDaena`) |
| `retiro-admin-web` | `#1` (SPA administrativa Vue 3) | Christian Puchaicela (`@ChristianPuchaicela`) |
| `retiro-mobile-app` | `#1` (App móvil Flutter: Padre, Guardia, Cuidador Fijo) | Esteban (`@estebanda2k1`) |

### Etiquetas estándar por repositorio

- **Comunes:** `type:epic`, `type:feature`, `type:integration`, `type:test`, `type:infra`, `security`, `enhancement`, `documentation`.
- **Área exclusiva por repo:** `area:backend` (`retiro-backend-api`), `area:web` (`retiro-admin-web`), `area:mobile` (`retiro-mobile-app`), `area:cross-repo` (coordinación en GitHub Project).

### Milestones sugeridos (orden de ejecución)

- **M0 — Contratos, modelo y base:** cierre de OpenAPI, JWT RS256, eventos RabbitMQ, `sql-init/` y Compose.
- **M1 — Backend núcleo y catálogos:** `ms-auth`, `ms-identidades`, `ms-instituciones`, `ms-estudiantes`, `ms-cuidadores`.
- **M2 — Integración de dominios y tiempo real:** `ms-retiros`, cierre de `ms-auditoria` y `ms-notificaciones`, extracción de `ms-chat`.
- **M3 — Clientes web y móvil:** flujos completos de `retiro-admin-web` y `retiro-mobile-app` contra el Gateway.
- **M4 — Pruebas E2E, seguridad y release:** flujo completo por Caddy HTTPS/WSS, fallos de dependencias y despliegue.

Dentro de M0 quedan fijos `BE-1.1`, `BE-4.4`, `BE-5.1`, `BE-5.2` e `INT-2.1`. `BE-5` es trabajo compartido del equipo backend: el padre `#8` solo coordina, no sustituye el servicio de cada dueño.

### Issues creados

El ID del plan va en el título. El número de GitHub es el de cada repositorio. `BE-2.7` quedó bajo el padre `#8` y cita `#9`. `BE-4.7` quedó bajo `#7` y cita `#5`. Los de coordinación `INT-*` viven en el backend y no tienen padre de código. `INT-1.1` (backend `#50`) quedó cerrado: el tablero ya está armado.

| ID | Issue |
|---|---|
| BE-1.1 … BE-1.12 | backend `#12` … `#23` |
| BE-2.1 … BE-2.7 | backend `#24` … `#30` |
| BE-3.1 … BE-3.7 | backend `#31` … `#37` |
| BE-4.1 … BE-4.7 | backend `#38` … `#44` |
| BE-5.1 … BE-5.5 | backend `#45` … `#49` |
| INT-1.1, INT-2.1, INT-3.1, INT-3.2 | backend `#50`, `#51`, `#52`, `#53` |
| WEB-1.1 … WEB-4.3 | web `#2` … `#23` |
| APP-1.1 … APP-5.3 | móvil `#2` … `#18` |

### Decisiones de negocio cerradas

- El padre registra al cuidador fijo. El administrador escolar lo aprueba. El temporal lo activa el padre, sin aprobación del colegio, por 1 a 7 días.
- Todos tienen foto del documento. La del padre y la del estudiante las entrega el padre en el colegio y las sube el administrador escolar (PNG o JPEG, máximo 5 MB). La de los cuidadores la sube el padre y solo se acepta PNG, máximo 5 MB. La cédula del padre también la escribe el colegio.
- El padre emite un QR dinámico propio (`es_titular`). No ocupa el cupo de 5. El fijo emite el suyo en su aplicación.
- El QR muestra un token opaco. La firma HMAC queda en el servidor. La cámara común no ve nombres.
- Salida normal y QR temporal: se pueden abrir hasta la hora de salida más la holgura (30 min por defecto, 15 a 45), que es también su vencimiento. La salida anticipada solo se genera antes de esa hora, dura los minutos que configuró el plantel (20 por defecto, 5 a 30) y también rota cada 30 s. Abrir el dinámico temprano no inicia esa caducidad.
- El estático temporal sirve una vez por estudiante y por día, y al día siguiente vuelve a servir dentro del rango. Una solicitud fija pendiente no ocupa el cupo de 5.
- `step_up` es contraseña más TOTP, dura 5 minutos desde la prueba y no se renueva al guardar. Revocar y crear un temporal lo exigen. Inactivar un estudiante también.
- La contraseña va de 10 a 64 caracteres, sin regla de composición ni caducidad periódica. Se rechazan las comunes y las que contienen el correo o el nombre del colegio. Argon2id usa al menos 19 MiB, 2 iteraciones y paralelismo 1. El secreto TOTP se muestra una sola vez.
- El primer administrador escolar nace en la postulación, con la clave que él escribió. Los siguientes los crea ese administrador; les llega clave temporal por correo.
- Padre, guardia y cuidador fijo reciben la clave temporal solo por correo, caduca a las 72 horas y en el primer ingreso la cambian y enrolan TOTP.
- La jornada del guardia la carga el administrador escolar al agregarlo: una hora de inicio, una hora de fin y los días. Fuera de ese tramo no escanea. En el QR ve nombres y números de documento y la foto del documento del estudiante y de quien retira, también la del padre. La ficha del titular no la trae: la puerta la pide a ms-identidades. No ve teléfono, correo ni dirección. Un QR presentado antes del margen se rechaza sin consumirlo y sin contar para las alertas.
- Tres QR inválidos en 10 minutos en la misma puerta avisan al colegio. Cinco, también al administrador del sistema. La cuenta del guardia no se bloquea.
- El access dura 15 minutos y el refresh 7 días, como `contracts/jwt.md`. El WSS autentica el primer mensaje JSON, espera 5 s y cierra con `4001`. El token no va en la URL.
- El push de la pantalla bloqueada dice «Retiro registrado». El nombre se ve dentro de la aplicación.
- No se agregan parentesco ni código de matrícula. Las políticas globales de umbrales quedan fuera de este lote.

---

## 1. Repositorio `retiro-backend-api` (Área: `area:backend`)

### Épica BE-1 — Identidad, autenticación e instituciones
- **Issues padre:** `#6`, `#8`, `#9` | **Etiquetas:** `type:epic`, `area:backend`, `security` | **Milestone:** M0–M1

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **BE-1.1** | Consolidar contratos OpenAPI y JWT RS256 (`contracts/jwt.md`) | `#6` | `@alison2704` (rev. `@Claudio-Oumar`, `@A-PerfectStranger`) | `type:integration`, `area:backend`, `security` | Ninguna (M0) | Contrato `/api/v1/auth/*` documentado y alineado con `contracts/jwt.md`: claims `sub` (`usuario_id`), `perfil_id`, `rol` (5 roles cerrados), `institucion_id`, `token_type`, `jti`, `iat`, `exp`, `step_up`; `access` 15 min, `refresh` 7 días, llaves montadas por secreto/volumen respetando `.gitignore`. El WSS no lleva el token en la URL. |
| **BE-1.2** | Implementar `ms-auth` (Argon2id, TOTP, bloqueo 3 intentos, recuperación 15 min) | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-1.1, BE-5.1, BE-1.12 | `db_auth` (`Usuario`, `TokenRecuperacion`); Argon2id con al menos 19 MiB, 2 iteraciones y paralelismo 1 (`m=19456`, `t=2`, `p=1`); contraseña de 10 a 64 caracteres, sin regla de composición ni caducidad periódica, con rechazo de claves comunes y de las que contienen el correo o el nombre del colegio; el secreto TOTP se muestra una sola vez, `totp_activo` queda en verdadero y el ingreso siguiente lo exige; bloqueo 15 min tras 3 intentos; recuperación de un solo uso por 15 min; clave temporal generada con `secrets`, enviada solo por correo, caduca a las 72 h y obliga al cambio y al enrolamiento; respuestas anti-enumeración. Cuenta `PENDIENTE` no obtiene JWT. |
| **BE-1.3** | Emisión RS256, revocación `jti_revocados` y `step_up` (contraseña + TOTP) | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-1.2, BE-5.2 | Emisión RS256 con llave privada fuera del repo y de la BD; `POST /api/v1/auth/reautenticar/` exige contraseña + TOTP y emite `step_up: true` por 5 min sin renovar la marca al usarla; bloquear una cuenta revoca sus `jti` y publica `cuenta.bloqueada` para invalidar pases. |
| **BE-1.4** | Implementar `ms-identidades` (`PerfilPersona`, `MembresiaInstitucion`, RBAC) | `#9` | `@Claudio-Oumar` | `type:feature`, `area:backend`, `security` | BE-1.1, BE-5.1 | `db_identidades` (3 tablas, con `AvisoPendiente`). `PerfilPersona.cedula` obligatoria. Membresía de `GUARDIA` con `puerta_id`, `hora_inicio`, `hora_fin` y `dias_semana` (un solo tramo). `ADMIN_SISTEMA` no tiene membresía escolar. Puede haber varios `ADMIN_ESCOLAR` activos y no se puede desactivar al último. Alta, baja y reactivación de membresías con `step_up`. Desactivar publica `membresia.desactivada`. |
| **BE-1.5** | Implementar `ms-instituciones`: postulación, aprobación/rechazo y suspensión | `#8` | `@A-PerfectStranger` | `type:feature`, `area:backend`, `security` | BE-1.1, BE-1.2, BE-1.3, BE-5.1 | `Institucion`, `Curso` y `Puerta`, sin `TokenVerificacion` y sin grado, paralelo ni matrícula. Postulación `PENDIENTE` hasta que `ADMIN_SISTEMA` aprueba o rechaza con `step_up`. Al aprobar, la cuenta usa la contraseña del formulario, sin verificar el correo. `GET /pendientes/` expone creador, resolutor y motivo. Suspender y reactivar también exigen `step_up`. |
| **BE-1.6** | Implementar cursos, puertas, zona horaria, retención y holgura | `#8` | `@A-PerfectStranger` | `type:feature`, `area:backend`, `security` | BE-1.5 | CRUD de `Curso.hora_salida` y `Puerta`. `zona_horaria` nace en `America/Guayaquil`. `retencion_foto_entrega_dias` acepta 30 a 365 y nace en 90. `holgura_minutos` acepta 15 a 45 y nace en 30. Cambiar retención u holgura exige `step_up`. El cuerpo no puede cambiar el `institucion_id` del JWT. |
| **BE-1.7** | Publicar OpenAPI y pruebas de `ms-auth`, `ms-identidades` y `ms-instituciones` | `#6` | `@alison2704` (pruebas de `#8` y `#9` en el mismo cierre, un padre GitHub) | `type:test`, `area:backend`, `security` | BE-1.3, BE-1.4, BE-1.6, BE-1.8, BE-1.10, BE-1.11 | OpenAPI de los tres servicios. Pruebas de TOTP mostrado una sola vez, bloqueo a los 3 intentos, `step_up` de 5 min, cuenta `PENDIENTE` sin JWT, ignorar `institucion_id`, `rol` y `usuario_id` del body, y `403` de `ADMIN_SISTEMA` sobre datos escolares. |
| **BE-1.8** | Alta de padre y de guardia con clave temporal | `#9` | `@Claudio-Oumar` (cuenta en `#6`, `@alison2704`) | `type:feature`, `area:backend`, `security` | BE-1.2, BE-1.3, BE-1.4, BE-1.12, BE-2.3 | `ADMIN_ESCOLAR` crea al padre con cédula y foto del documento obligatorias, y al guardia con puerta y jornada (inicio, fin y días) en el mismo alta. La foto del padre la entrega él en el colegio. La clave temporal sale solo por correo. El primer ingreso obliga a cambiarla y a enrolar TOTP. Desactivar exige `step_up`. |
| **BE-1.9** | Alta de administradores escolares adicionales | `#9` | `@Claudio-Oumar` (cuenta en `#6`, `@alison2704`) | `type:feature`, `area:backend`, `security` | BE-1.3, BE-1.4, BE-1.5, BE-1.12 | Solo el administrador ya activo, con `step_up`, añade otro `ADMIN_ESCOLAR` del mismo plantel. No abre una postulación nueva. La clave temporal sale por correo. No se puede dejar el plantel sin un administrador activo. |
| **BE-1.10** | Consulta y bloqueo de cuentas globales | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-1.3, BE-1.4 | `ADMIN_SISTEMA` lista cuentas por rol, institución y estado, bloquea y desbloquea con `step_up`, y ve claves temporales pendientes. Sustituir un administrador escolar también exige `step_up` y no deja el plantel en cero. El bloqueo no devuelve la contraseña e invalida los pases de esa cuenta. |
| **BE-1.11** | Editar la ficha del plantel | `#8` | `@A-PerfectStranger` | `type:feature`, `area:backend`, `security` | BE-1.3, BE-1.5 | `ADMIN_ESCOLAR` actualiza nombre, RUC, dirección, teléfono y responsable de su institución. Esos campos no piden `step_up`. El cuerpo no puede cambiar `institucion_id`, `rol` ni `usuario_id`. Zona horaria, retención y holgura siguen en BE-1.6. |
| **BE-1.12** | Correo transaccional SMTP para claves temporales y recuperación | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-5.1 | Envío TLS al correo de la cuenta, sin datos de menores en el cuerpo. El administrador ve «enviado», no la clave. Mismo mensaje si el correo no existe. |

---

### Épica BE-2 — Estudiantes, representantes y cuidadores
- **Issues padre:** `#8`, `#9` | **Etiquetas:** `type:epic`, `area:backend`, `security` | **Milestone:** M1

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **BE-2.1** | Implementar padrón estudiantil en `ms-estudiantes` | `#8` | `@A-PerfectStranger` | `type:feature`, `area:backend` | BE-1.4, BE-1.6 | `Estudiante` y `RelacionPadreEstudiante` con las columnas del ER, sin parentesco ni código de matrícula. CRUD por `ADMIN_ESCOLAR`: curso, cédula, fecha de nacimiento, horario especial y activación. Inactivar exige `step_up`. Sin FKs entre bases. `ADMIN_SISTEMA` recibe 403. El body no cambia `institucion_id`, `rol` ni `usuario_id`. |
| **BE-2.2** | Implementar vínculos legales padre-estudiante | `#8` | `@A-PerfectStranger` | `type:feature`, `area:backend`, `security` | BE-2.1, BE-1.8 | Alta y revocación de `RelacionPadreEstudiante` por `ADMIN_ESCOLAR`, con `step_up` al revocar. Un `PADRE` solo ve hijos vigentes. Hay consulta de estudiantes sin representante. El pase `es_titular` lo crea `BE-2.5` cuando el vínculo queda vigente. |
| **BE-2.3** | Validar, cifrar y guardar fotos de documento | `#8` | `@A-PerfectStranger` | `type:feature`, `area:backend`, `security` | BE-2.1, BE-5.2 | Validador único: máximo 5.242.880 bytes, rechazo de archivo vacío, cabecera mágica obligatoria, decodificación real, mínimo 200 px por lado, máximo 20 megapíxeles, recodificación sin metadatos y cifrado Fernet. La llave Fernet queda fuera de la BD y del repo. Estudiante y padre aceptan PNG o JPEG. El cuidador, en `BE-2.4`, solo PNG. `Estudiante.foto_key` se borra al inactivar. |
| **BE-2.4** | Implementar `ms-cuidadores`: fijos (con cuenta) y temporales (sin cuenta) | `#9` | `@Claudio-Oumar` | `type:feature`, `area:backend`, `security` | BE-1.2, BE-1.4, BE-1.12, BE-2.2, BE-2.3, BE-5.2 | Cuatro tablas. Si dos padres registran al mismo fijo con nombre o correo distintos, no se crea la cuenta hasta que el administrador lo resuelva con `step_up`. La foto del fijo y del temporal la sube el padre y solo se acepta PNG (`.png`, `image/png`, cabecera `89 50 4E 47`). El fijo, al aprobarse, crea cuenta y perfil y recibe clave temporal por correo. El temporal no tiene cuenta, teléfono ni correo. `es_titular` no crea otra cuenta: usa la foto del padre que subió el colegio. |
| **BE-2.5** | Implementar ciclo de vida de autorizaciones, cupo de 5 y firma HMAC-SHA256 | `#9` | `@Claudio-Oumar` | `type:feature`, `area:backend`, `security` | BE-1.3, BE-2.2, BE-2.4 | Al vincular un padre, crea su cuidador `es_titular`, aprobado y fuera del cupo, sin otra cuenta. El padre solicita al fijo y crea al temporal con `step_up`. El administrador aprueba o rechaza al fijo con `step_up`. No se aprueba una solicitud con datos en conflicto. Revocar, el padre o el administrador, también exige `step_up`. El temporal nace `APROBADA`, con rango de 1 a 7 días. El cupo de 5 cuenta solo delegados vigentes: una solicitud fija pendiente no lo ocupa. Revocar o vencer lo libera. Firma HMAC con la clave fuera de la BD. Publica `autorizacion.revocada`. |
| **BE-2.6** | Implementar `PersonaBloqueada` y retención de foto de documento | `#9` | `@Claudio-Oumar` | `type:feature`, `area:backend`, `security` | BE-2.4, BE-2.5, BE-5.2 | Bloqueo por estudiante y cédula impide emitir o validar. La foto del fijo y del temporal se conserva mientras quede una autorización pendiente o vigente, y se borra de MinIO cuando todas quedan rechazadas, revocadas o completadas. |
| **BE-2.7** | Pruebas cruzadas de estudiantes, membresías y cuidadores | `#8`, `#9` | `@A-PerfectStranger`, `@Claudio-Oumar` | `type:test`, `area:backend`, `security` | BE-2.3, BE-2.6 | Publica el OpenAPI de `ms-estudiantes` y `ms-cuidadores`. Prueba cupo de 5, que la solicitud pendiente no lo ocupa, bloqueo, revocación por estudiante, eliminación de fotos cifradas, `403` de `ADMIN_SISTEMA` y que el body no cambie `institucion_id`, `rol` ni `usuario_id`. |

---

### Épica BE-3 — Pases QR y operación de retiro (`ms-retiros`)
- **Issue padre:** `#6` | **Etiquetas:** `type:epic`, `area:backend`, `security` | **Milestone:** M2

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **BE-3.1** | Emisión de pases con token opaco (`SesionSalida`, `PaseQR`) | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-2.5, BE-1.6, BE-5.2 | Cuatro tablas del ER. `SesionSalida` es la sesión del QR, no la jornada del guardia, y guarda la modalidad. El QR contiene un token de `secrets`; la base guarda `hash_token`, no nombres. Salida normal del padre o del fijo: se abre desde la hora de apertura del plantel hasta la hora de salida más la holgura, que es su vencimiento. Abrirlo temprano no lo vence al cumplirse la duración anticipada. Salida anticipada: solo antes de la hora de salida y dura los minutos que configuró el plantel. Temporal: el mismo estático vale cada día del rango hasta la hora de salida más la holgura. El dinámico rota cada 30 s. La clave HMAC no sale del servidor. |
| **BE-3.2** | Consumo por día y protección anti-replay en Redis | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-3.1 | El primer escaneo válido del día consume ese día. El estático temporal vuelve a servir al día siguiente dentro del rango y no queda marcado como usado para siempre. Un QR vencido, repetido ese día o con firma alterada se rechaza y no bloquea al guardia. Puerta equivocada no lo consume. Tres inválidos en 10 minutos en la misma puerta avisan al colegio; cinco en la misma puerta, también al administrador del sistema. |
| **BE-3.3** | Pases grupales e invalidación ante revocación | `#6` | `@alison2704` (coord. `@Claudio-Oumar`) | `type:integration`, `area:backend`, `security` | BE-2.5, BE-3.1 | Solo agrupa hermanos del mismo padre con la misma hora de salida. Consume `autorizacion.revocada`, `cuenta.bloqueada` y `membresia.desactivada`: el QR grupal muere y se puede reemitir con los hijos que sigan autorizados. Una cuenta bloqueada no vuelve a emitir QR. |
| **BE-3.4** | Validación en puerta (`pybreaker` fail-closed) y entrega parcial | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-1.4, BE-1.6, BE-2.2, BE-2.6, BE-3.2 | `POST /api/v1/retiros/validar/` solo responde a `GUARDIA`, en su puerta y dentro de la jornada que cargó el administrador escolar. Si una dependencia no responde, la puerta niega. La respuesta trae nombres, números de documento y la foto del documento del estudiante y de quien retira, también la del padre, descifradas solo para esa respuesta. La del padre no sale de la ficha del titular: la puerta la pide a ms-identidades. No trae teléfono, correo ni dirección. Un QR anterior al margen no se consume ni cuenta para las alertas. Otro rol recibe 403. La entrega parcial deja a los no entregados para un pase nuevo ese día. |
| **BE-3.5** | Registro atómico de `Retiro`, evidencia cifrada y purga | `#6` | `@alison2704` | `type:feature`, `area:backend`, `security` | BE-3.4, BE-1.6, BE-5.2 | Unicidad por pase, estudiante y día local, y por estudiante ya entregado y día local. El QR estático deja una entrega por día. Los no entregados de una entrega parcial pueden salir con otro pase ese día. Evidencia de hasta 5 MB, PNG o JPEG, cifrada con Fernet; la llave queda fuera de la BD y del repo. La leen el padre vinculado y el administrador escolar; guardia y administrador del sistema reciben 403. Un job borra el objeto al cumplir `retencion_foto_entrega_dias`. |
| **BE-3.6** | Publicar `retiro.confirmado` y `pase.emitido` | `#6` | `@alison2704` (coord. `@EveRocha11`) | `type:integration`, `area:backend` | BE-3.5, BE-4.4 | Publicación idempotente. El evento interno puede llevar identificadores. El texto visible del push lo arma `ms-notificaciones`, no este productor. |
| **BE-3.7** | Pruebas completas de QR, entrega parcial, día local y fallos | `#6` | `@alison2704` | `type:test`, `area:backend`, `security` | BE-3.6 | Publica el OpenAPI de `ms-retiros`. Cubre replay, expiración, firma adulterada, puerta errónea, tres y cinco inválidos en la misma puerta, persona bloqueada, entrega parcial, doble retiro del mismo estudiante en el mismo día local, `403` de `ADMIN_SISTEMA`, caída de dependencias y fallos de MinIO/RabbitMQ. |

---

### Épica BE-4 — Auditoría, notificaciones y chat
- **Issues padre:** `#7` (`ms-auditoria`, `ms-notificaciones`), `#5` (`ms-chat`) | **Etiquetas:** `type:epic`, `area:backend` | **Milestone:** M1–M2

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **BE-4.1** | Completar bitácora append-only e integridad (`ms-auditoria`) | `#7` | `@EveRocha11` | `type:feature`, `area:backend`, `security` | BE-5.1, BE-5.2 | `EventoAuditoria` con `ip_origen`. La preimagen del hash es `institucion_id`, `secuencia`, fecha, actor, categoría, tipo, resultado, IP, detalle y `hash_anterior`. Triggers inmutables. Si la cadena no verifica, el endpoint publica alerta. |
| **BE-4.2** | Consolidar vistas de auditoría técnica (`ADMIN_SISTEMA`) vs. operativa (`ADMIN_ESCOLAR`) | `#7` | `@EveRocha11` | `type:feature`, `area:backend`, `security` | BE-4.1 | `GET /api/v1/auditoria/` restringe `ADMIN_SISTEMA` a `TECNICA` / `institucion_id = 0` y `ADMIN_ESCOLAR` a `OPERATIVA` de su institución; filtros por fecha/tipo/resultado y cero secretos en `detalle`. *(Base implementada; completar filtros y pruebas con stack real).* |
| **BE-4.3** | Consolidar `ms-notificaciones` y despacho FCM | `#7` | `@EveRocha11` | `type:feature`, `area:backend`, `security` | BE-4.4, BE-5.1 | Dos tablas: `Notificacion` y `DispositivoFCM`. Alta y baja en `/api/v1/notificaciones/dispositivos-fcm/`, historial y marcar leída. El push externo dice «Retiro registrado». Dentro de la aplicación, el aviso guarda nombre del hijo, quién lo retiró y la hora. |
| **BE-4.4** | Especificar contrato versionado de eventos RabbitMQ | `#7` | `@EveRocha11` (coautores `@alison2704`, `@A-PerfectStranger`, `@Claudio-Oumar`) | `type:integration`, `area:backend` | BE-1.1 | Colas `audit.events`, `notificaciones.eventos` y `alertas.actividad_sospechosa`, con `event_id`, reintentos y DLQ. Eventos mínimos: `auth.login`, `auth.bloqueo`, `auth.totp_invalido`, `auth.recuperacion`, `institucion.estado`, `autorizacion.revocada`, `cuenta.bloqueada`, `membresia.desactivada`, `retiro.confirmado`, `pase.emitido` y `qr.firma_invalida`. Hito M0. |
| **BE-4.5** | Crear `ms-chat` con modelo oficial de 4 tablas y WSS sobre Daphne | `#5` | `@GenesisDaena` | `type:feature`, `area:backend`, `security` | BE-1.1, BE-5.1, BE-5.2 | `db_chat` (**4 tablas oficiales**: `SalaChat`, `SalaParticipante`, `MensajeChat`, `LecturaMensajeChat`); ASGI sobre `daphne`; autenticación JWT en el primer mensaje JSON (sin token en URL, timeout 5 s, cierre `4001`); sanitización XSS; aislamiento por institución y **bloqueo estricto de `ADMIN_SISTEMA`**; purga a 90 días. |
| **BE-4.6** | Extraer chat desde `ms-notificaciones` hacia `ms-chat` sin regresión | `#5` (revisión obligatoria de `#7`) | `@GenesisDaena` (coord. `@EveRocha11`) | `type:integration`, `area:backend` | BE-4.3, BE-4.5, BE-5.3 | Rutas `/api/v1/chat/*` y `WS /ws/chat/` las sirve `ms-chat`. `ms-notificaciones` conserva `/api/v1/notificaciones/*` y `WS /ws/notificaciones/`. |
| **BE-4.7** | Pruebas de consumidores RabbitMQ, FCM, WSS y aislamiento en chat/notificaciones | `#5`, `#7` | `@EveRocha11`, `@GenesisDaena` | `type:test`, `area:backend`, `security` | BE-4.3, BE-4.6 | Publica el OpenAPI de `ms-auditoria`, `ms-notificaciones` y `ms-chat`. Prueba duplicados, reintentos, payloads sanitizados (`FDP_ETC.2`), denegación `403` a `ADMIN_SISTEMA` en chat, desconexión/reconexión WSS y purga de mensajes. |

---

### Épica BE-5 — Plataforma, Gateway, observabilidad y CI/CD
- **Issues padre:** `#5`–`#9` (infraestructura transversal) | **Etiquetas:** `type:epic`, `type:infra`, `area:backend`, `security` | **Milestone:** M0–M2

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **BE-5.1** | Crear `sql-init` (9 BDs) y el Compose base | `#8` (coord., no dueño único) | Equipo backend, coord. `@A-PerfectStranger` | `type:infra`, `area:backend`, `security` | Ninguna (M0) | 9 bases y 9 logins confinados. Secretos por entorno, sin copiar contraseñas del documento de arquitectura. Cada dueño agrega su servicio, su `/health` y, si aplica, `daphne`. Los workers de auditoría, notificaciones y alertas entran con su servicio. |
| **BE-5.2** | Configurar Redis, RabbitMQ, MinIO y llaves JWT, HMAC y Fernet | `#8` (coord.) | Equipo backend, coord. `@A-PerfectStranger` | `type:infra`, `area:backend`, `security` | BE-5.1 | Redes internas. Credenciales en `.env.example` sin valores reales. Llave pública JWT, clave HMAC y llave Fernet montadas por secreto, fuera del repo y de las bases. Hito M0. |
| **BE-5.3** | Configurar `gateway/Caddyfile` con rutas HTTPS/WSS y cabeceras de seguridad | `#8` (coord.) | `@A-PerfectStranger` | `type:infra`, `area:backend`, `security` | BE-5.1 | Punto de entrada único `/api/v1/*` y `/ws/*` hacia los 9 servicios; TLS 1.3, HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` y rate limiting contra DoS. |
| **BE-5.4** | Configurar observabilidad (`django-prometheus`, Prometheus, Grafana) y CI (`pytest` + `bandit`) | `#8` (coord.) | `@A-PerfectStranger` + dueños de servicio | `type:infra`, `type:test`, `area:backend` | BE-5.1 | Workflow `.github/workflows/ci.yml` ejecutando `pytest` (con `pika` y `pytest-asyncio`), chequeo de migraciones, `bandit` y build Docker; métricas `/metrics` y tableros base. |
| **BE-5.5** | Documentar despliegue, rotación de secretos y retiro ordenado de `src/` | `#8` (coord.) | `@A-PerfectStranger` (rev. equipo) | `type:infra`, `documentation`, `security` | BE-5.4 | Guía reproducible de despliegue sin secretos en Git; verificación de retiro progresivo de `src/apps/*` solo cuando cada microservicio pase sus pruebas de integración. |

---

## 2. Repositorio `retiro-admin-web` (Área: `area:web`)

### Épica WEB-1 — Base SPA, autenticación y componentes accesibles
- **Issue padre:** `#1` | **Responsable:** `@ChristianPuchaicela` | **Etiquetas:** `type:epic`, `area:web` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **WEB-1.1** | Crear scaffold Vue 3 + Vite + TypeScript + Pinia + Vue Router y navegación por rol | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web` | BE-1.1 | Estructura `src/` inicial; layouts y guards separados para `ADMIN_SISTEMA` y `ADMIN_ESCOLAR`; URL del Gateway configurada vía `VITE_API_BASE_URL` sin secretos en bundle. |
| **WEB-1.2** | Implementar login, 2FA TOTP obligatorio y reautenticación `step_up` | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-1.1, BE-1.3 | Flujo credenciales + TOTP (`/api/v1/auth/*`); manejo de bloqueo temporal (3 intentos / 15 min) sin enumeración; modal de reautenticación **contraseña + TOTP** para acciones sensibles. |
| **WEB-1.3** | Implementar recuperación de contraseña y cambio obligatorio de clave temporal | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-1.1, BE-1.2 | Token de 15 min; primer ingreso obliga a cambiar la temporal y a enrolar TOTP, y el secreto se muestra una sola vez; la clave acepta 10 a 64 caracteres, rechaza las comunes y las que contienen el correo o el nombre del colegio, sin exigir símbolo ni mayúscula y sin caducidad periódica. |
| **WEB-1.4** | Gestión de sesión, refresh token, cierre y pantalla de acceso denegado | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-1.2 | Renovación vía `POST /api/v1/auth/refresh/`, limpieza completa de estado al cerrar sesión/expirar, pantalla `403` si un rol intenta navegar a rutas ajenas. |
| **WEB-1.5** | Biblioteca de componentes comunes accesibles y estados de red | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web` | WEB-1.1 | Tablas paginadas, formularios con errores accesibles, modales de confirmación, estados carga/vacío/error y navegación por teclado. |

---

### Épica WEB-2 — Portal del Administrador del Sistema (`ADMIN_SISTEMA`)
- **Issue padre:** `#1` | **Responsable:** `@ChristianPuchaicela` | **Etiquetas:** `type:epic`, `area:web` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **WEB-2.1** | Dashboard global de plataforma y salud de servicios | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web` | WEB-1.4, BE-1.5, BE-1.10, BE-5.1, BE-5.3 | Instituciones por estado, cuentas bloqueadas y `/health` de los 9 servicios a través de Caddy. Cero estudiantes, retiros o evidencias. |
| **WEB-2.2** | Bandeja de postulaciones institucionales (aprobar/rechazar) | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-2.1, BE-1.5 | Listado filtrable de pendientes, detalle de institución y administrador postulado, aprobación y rechazo con motivo obligatorio y confirmación `step_up`. |
| **WEB-2.3** | Directorio de instituciones (suspender/reactivar) | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-2.1, BE-1.5 | Listado/detalle por estado, acciones suspender/reactivar con motivo y `step_up`, historial de resolución. |
| **WEB-2.4** | Supervisión global de cuentas y administradores escolares | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-2.1, BE-1.9, BE-1.10 | Filtros por rol, institución y estado. Bloquear y desbloquear con `step_up`. Sustituir administrador escolar sin dejar el plantel en cero. Ver claves temporales pendientes, sin mostrar la clave. |
| **WEB-2.5** | Bitácora técnica y alertas en vivo | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-2.1, BE-4.2, BE-4.3, BE-4.6 | Lectura de eventos `TECNICA` y `institucion_id = 0`, con secuencia y hashes. Las alertas en vivo llegan por `WS /ws/notificaciones/`. Sin chat escolar ni eventos `OPERATIVA`. |

---

### Épica WEB-3 — Portal del Administrador Escolar (`ADMIN_ESCOLAR`)
- **Issue padre:** `#1` | **Responsable:** `@ChristianPuchaicela` | **Etiquetas:** `type:epic`, `area:web` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **WEB-3.1** | Postulación pública de institución y confirmación de estado | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-1.1, BE-1.5 | Formulario público de institución + credenciales de Administrador Escolar; mensaje de estado pendiente/rechazado sin habilitar el panel antes de aprobación. |
| **WEB-3.2** | Dashboard escolar del plantel | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web` | WEB-1.4, BE-2.2, BE-2.5, BE-4.3 | Solo el `institucion_id` del token: solicitudes fijas pendientes, alertas y alumnos sin representante. |
| **WEB-3.3** | Gestión de estudiantes (listado, alta, edición, foto y horario especial) | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.2, BE-2.1, BE-2.3 | Alta, edición y activación. El colegio sube la foto del documento que el padre entregó: PNG o JPEG, máximo 5 MB. También curso y horario especial. |
| **WEB-3.4** | Gestión de padres y vínculos legales | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.3, BE-1.8, BE-2.2 | Alta del padre con cédula y foto del documento obligatorias. Esa foto la entrega el padre en el colegio y la sube el administrador (PNG o JPEG, máximo 5 MB). El formulario no muestra la clave temporal. Revocar el vínculo exige `step_up`. |
| **WEB-3.5** | Cursos, puertas y guardias con jornada | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.2, BE-1.6, BE-1.8 | CRUD de cursos y puertas. Al agregar un guardia, el administrador escolar define en ese formulario la puerta, la hora de inicio, la hora de fin y los días. Un solo tramo. |
| **WEB-3.6** | Bandeja de cuidadores fijos y revocación | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.3, BE-2.5 | Aprobar o rechazar solo solicitudes fijas, resolver datos en conflicto comparando ambas propuestas, y revocar fijos o temporales, siempre con `step_up`. El temporal no aparece como pendiente de aprobación. La evidencia de entrega queda en WEB-3.8. |
| **WEB-3.7** | Mi institución: datos, zona horaria, retención y holgura | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.2, BE-1.6, BE-1.11 | Editar nombre, RUC, dirección, teléfono, responsable y zona horaria. Retención de 30 a 365. Holgura de 15 a 45. Solo retención y holgura piden `step_up`. |
| **WEB-3.8** | Evidencia de retiros del plantel | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.3, BE-3.5 | El administrador escolar consulta la foto de entrega de su institución. No puede descargarla a una carpeta pública del navegador. |
| **WEB-3.9** | Notificaciones, chat y bitácora operativa | `#1` | `@ChristianPuchaicela` | `type:feature`, `area:web`, `security` | WEB-3.2, BE-4.2, BE-4.3, BE-4.6 | Bandeja con marcar leída, chat WSS y bitácora `OPERATIVA` de solo lectura. |

---

### Épica WEB-4 — Integración, pruebas y despliegue web
- **Issue padre:** `#1` | **Responsable:** `@ChristianPuchaicela` | **Etiquetas:** `type:epic`, `area:web` | **Milestone:** M3–M4

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **WEB-4.1** | Integrar cliente HTTP/WSS con esquemas OpenAPI publicados | `#1` | `@ChristianPuchaicela` | `type:integration`, `area:web` | WEB-2.*, WEB-3.*, BE-1.7, BE-2.7, BE-3.7, BE-4.7 | DTOs alineados al OpenAPI de cada servicio consumido. Sin mocks. WSS con el primer mensaje JSON. |
| **WEB-4.2** | Pruebas de roles, aislamiento multi-tenant y accesibilidad | `#1` | `@ChristianPuchaicela` | `type:test`, `area:web`, `security` | WEB-4.1 | Pruebas automatizadas de ambos portales, redirección `403`, bloqueo de datos operativos para `ADMIN_SISTEMA`, contraste y navegación por teclado. |
| **WEB-4.3** | Configurar lint, build y CI/CD web (`.github/workflows/deploy.yml`) | `#1` | `@ChristianPuchaicela` | `type:infra`, `type:test`, `area:web` | WEB-4.2 | Pipeline reproducible (`npm ci`, lint, test, `npm run build`); despliegue estático seguro con cabeceras CSP y sin secretos en el artefacto. |

---

## 3. Repositorio `retiro-mobile-app` (Área: `area:mobile`)

### Épica APP-1 — Base Flutter, autenticación segura y protección local
- **Issue padre:** `#1` | **Responsable:** `@estebanda2k1` | **Etiquetas:** `type:epic`, `area:mobile` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **APP-1.1** | Crear scaffold Flutter y navegación separada por rol (`PADRE`, `GUARDIA`, `CUIDADOR_FIJO`) | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile` | BE-1.1 | Estructura `lib/` por features; configuración explícita de URL del Gateway por ambiente; sin flujos de login para Cuidador Temporal. |
| **APP-1.2** | Implementar login, 2FA TOTP, bloqueo (3 intentos) y recuperación (15 min) | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-1.1, BE-1.2, BE-1.3 | Login con TOTP, bloqueo 3/15, recuperación de 15 min y cambio de clave temporal más enrolamiento TOTP en el primer ingreso de padre, guardia y fijo. El secreto se muestra una sola vez. La clave va de 10 a 64 caracteres, sin símbolo obligatorio, y rechaza comunes y las que contienen el correo o el nombre del colegio. Mensajes genéricos. |
| **APP-1.3** | Almacenamiento seguro de sesión, limpieza en memoria y bloqueo de capturas (`FLAG_SECURE`) | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-1.2 | Tokens en almacenamiento seguro del SO, nunca en logs/URLs; bloqueo de capturas en flujos sensibles de Guardia (`FDP_RIP.1`); estados de carga/error/offline sin falsos positivos. |

---

### Épica APP-2 — Flujos del Padre (`PADRE`)
- **Issue padre:** `#1` | **Responsable:** `@estebanda2k1` | **Etiquetas:** `type:epic`, `area:mobile` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **APP-2.1** | Inicio familiar, listado/detalle de hijos vinculados y fotos autorizadas | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-1.3, BE-2.2, BE-2.3 | Solo muestra hijos del padre autenticado; carga de fotos en memoria sin caché persistente innecesaria. |
| **APP-2.2** | Registrar cuidador fijo o temporal | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-2.1, BE-2.4, BE-2.5, BE-3.1 | El padre elige el tipo y sube la foto del documento solo en PNG, máximo 5 MB. Fijo: también el correo, y queda pendiente. Temporal: sin correo, rango de 1 a 7 días, y el QR estático sale al confirmar con `step_up`. Compartir usa el share del teléfono. El cupo de 5 no cuenta su propio pase. |
| **APP-2.3** | Revocar autorizaciones con reautenticación (`step_up` contraseña + TOTP) | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-2.2, BE-1.3, BE-2.5, BE-3.3 | Confirmación indicando estudiante afectado e invalidación de QR grupal activo; flujo `POST /api/v1/auth/reautenticar/` con contraseña + TOTP. |
| **APP-2.4** | QR dinámico del padre, historial y evidencia | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-2.1, BE-3.1, BE-3.5 | Salida normal y salida anticipada, esta última solo antes de la hora de salida, y solo con hijos de la misma hora. El QR lo emite el backend y rota cada 30 s. Si la cuenta está bloqueada, la pantalla no lo muestra. El historial interno muestra nombre del hijo y de quien retiró. La evidencia no se guarda en la galería. Mostrar el QR del día no pide `step_up`. |
| **APP-2.5** | Notificaciones FCM y chat del padre | `#1` | `@estebanda2k1` | `type:integration`, `area:mobile` | APP-1.3, BE-4.3, BE-4.6 | Registro del dispositivo. En la pantalla bloqueada solo «Retiro registrado». Al abrir la aplicación se ven el nombre del hijo y quién lo retiró. Chat con JWT en el primer mensaje. |

---

### Épica APP-3 — Flujos del Guardia (`GUARDIA`)
- **Issue padre:** `#1` | **Responsable:** `@estebanda2k1` | **Etiquetas:** `type:epic`, `area:mobile`, `security` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **APP-3.1** | Puerta asignada, jornada y escáner QR | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-1.3, BE-1.4, BE-3.2 | La puerta y la jornada vienen del backend. Fuera de jornada el escáner no opera. Un QR inválido muestra el rechazo y permite escanear el siguiente. |
| **APP-3.2** | Resultado del escaneo y evidencia de entrega | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-3.1, BE-3.4, BE-3.5 | Muestra nombres, números de documento y la foto del documento del estudiante y de quien retira, también la del padre. No muestra teléfono, correo ni dirección. Las fotos se descifran en memoria. La evidencia que captura el guardia acepta PNG o JPEG, máximo 5 MB, y no va a galería, caché ni logs. |
| **APP-3.3** | Confirmación idempotente de retiro y limpieza de datos temporales al salir | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-3.2 | Prevención de doble envío; no mostrar éxito sin confirmación del servidor; limpieza de imágenes/identidades en memoria al cerrar resultado, suspender app o expirar sesión. |

---

### Épica APP-4 — Flujos del Cuidador Fijo (`CUIDADOR_FIJO`)
- **Issue padre:** `#1` | **Responsable:** `@estebanda2k1` | **Etiquetas:** `type:epic`, `area:mobile` | **Milestone:** M3

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **APP-4.1** | Inicio, perfil y estudiantes con autorización vigente para Cuidador Fijo | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile` | APP-1.2, BE-2.4, BE-2.5 | Cambio forzoso de clave temporal al primer ingreso; lista únicamente los estudiantes con autorización aprobada vigente (nunca otros estudiantes). |
| **APP-4.2** | QR dinámico del cuidador fijo | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile`, `security` | APP-4.1, BE-3.1, BE-3.3 | Salida normal, que se puede abrir hasta la hora de salida más la holgura, y salida anticipada por los minutos que configuró el plantel, solo antes de la hora de salida. La imagen rota cada 30 s. Mostrar el QR no pide `step_up`. El fijo no recibe el código por WhatsApp. Si lo revocan o bloquean la cuenta, la pantalla deja de mostrarlo. |
| **APP-4.3** | Consulta de autorizaciones vigentes/revocadas y avisos permitidos | `#1` | `@estebanda2k1` | `type:feature`, `area:mobile` | APP-4.1, BE-2.5, BE-4.3 | Solo lectura de autorizaciones propias y avisos sanitizados; sin acciones reservadas a Padre o Administrador Escolar. |

---

### Épica APP-5 — Integración, pruebas en dispositivo y release móvil
- **Issue padre:** `#1` | **Responsable:** `@estebanda2k1` | **Etiquetas:** `type:epic`, `area:mobile` | **Milestone:** M3–M4

| ID | Título | Padre | Responsable | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|---|
| **APP-5.1** | Integrar REST, WSS y FCM con contratos publicados detrás de Caddy | `#1` | `@estebanda2k1` | `type:integration`, `area:mobile` | APP-2.*, APP-3.*, APP-4.*, BE-2.7, BE-3.7, BE-4.7, BE-5.3 | Eliminación de mocks temporales; autenticación WSS en primer mensaje JSON (`auth` -> `auth.ok`); reconexión controlada y manejo de `4001`. |
| **APP-5.2** | Pruebas automatizadas y en dispositivo físico (QR, seguridad, offline, `FLAG_SECURE`) | `#1` | `@estebanda2k1` | `type:test`, `area:mobile`, `security` | APP-5.1 | Cobertura de los 3 roles, QR vencido/reutilizado, entrega parcial, bloqueo de capturas y ausencia de archivos/fotos en caché o galería. |
| **APP-5.3** | Pipeline CI/CD móvil (`flutter analyze`, `flutter test`, APK Release) | `#1` | `@estebanda2k1` | `type:infra`, `type:test`, `area:mobile` | APP-5.2 | Workflow `.github/workflows/build-apk.yml`; firma de release separada con secretos en GitHub Environments; cero keystores en Git. |

---

## 4. Coordinación Cross-Repo (Área: `area:cross-repo` · GitHub Project de `SW-SEGURO-APP-PRETIRO`)

| ID | Título | Coordinador sugerido | Etiquetas | Dependencias | Criterios de aceptación |
|---|---|---|---|---|---|
| **INT-1.1** | Configurar GitHub Project organizacional con vistas (`Status`, `Priority`, `Repository`, `Owner`, `Milestone`) | Mantenedor/a org | `type:epic`, `area:cross-repo` | Ninguna | Tablero único en `SW-SEGURO-APP-PRETIRO` enlazando padres `#5–#9` (backend), `#1` (web) y `#1` (móvil) con sus subtareas hijas. |
| **INT-2.1** | Congelar contratos M0: OpenAPI, JWT, WSS y eventos RabbitMQ | `@A-PerfectStranger` + dueños | `type:integration`, `area:cross-repo`, `security` | BE-1.1, BE-4.4, BE-1.7, BE-2.7, BE-3.7, BE-4.7 | Web y móvil consumen los contratos publicados. Un cambio incompatible lo revisan el backend y los clientes afectados. |
| **INT-3.1** | Prueba E2E completa a través de Caddy Gateway | `@A-PerfectStranger` + todos | `type:test`, `area:cross-repo`, `security` | BE-5.3, WEB-4.1, APP-5.1 | Recorrido en vivo: postulación, alta de padre con cédula, fijo aprobado, temporal sin aprobación, QR del padre, escaneo en jornada, push genérico, detalle dentro de la app, evidencia cifrada, chat y bitácora. |
| **INT-3.2** | Pruebas de resiliencia, fallos de red/dependencias y ensayo de release coordinado | `@A-PerfectStranger` + todos | `type:test`, `area:cross-repo`, `security` | INT-3.1 | Validar `pybreaker` fail-closed, Redis/QR consumido, reintentos/idempotencia RabbitMQ, desconexión WSS, health checks y procedimiento de reversión. |
