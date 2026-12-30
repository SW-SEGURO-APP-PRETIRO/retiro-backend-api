# Arquitectura de microservicios y stack tecnológico

**Escuela Politécnica Nacional** | **Materias:** Aplicaciones Web Avanzadas & Desarrollo de Software Seguro | **GR5:** Eduardo Arcos, Katiuska Lita (Alison), Claudio Peñaherrera, Evelin Rocha, Génesis Vásconez, Chris, Esteban

## 1. Visión General de la Evolución Arquitectónica (Monolito Modular vs. Microservicios)

### 1.1. Transición Estructural hacia Sistemas Desacoplados

Durante el primer bimestre, el Sistema de Retiro Escolar Seguro se concibió bajo una arquitectura de Monolito Modular orquestada íntegramente con Django, renderizado del lado del servidor mediante Django Templates, WebSockets acoplados vía Django Channels, y una base de datos relacional centralizada en Microsoft SQL Server asistida por Redis y el proxy inverso Caddy. Si bien este enfoque aseguró cohesión transaccional y simplicidad en el despliegue inicial, presentó acoplamiento de ciclo de vida, contención en esquemas compartidos y un despliegue monolítico donde cualquier alteración en el módulo de notificaciones o retiros impactaba la totalidad del sistema.

Para el segundo bimestre, el sistema evoluciona hacia una arquitectura de microservicios distribuida, desacoplada y orientada a eventos. El frontend web se independiza como una Single Page Application (SPA), complementado con una aplicación móvil nativa. La capa perimetral adopta un API Gateway robusto encargado de la terminación TLS, el enrutamiento inteligente de tráfico y la defensa en profundidad perimetral contra ataques de denegación de servicio (DoS). El núcleo de negocio se distribuye en nueve microservicios autónomos, coordinados mediante comunicación asíncrona de alto rendimiento y resiliencia en red, completado con observabilidad continua y un pipeline declarativo de Integración y Entrega Continua (CI/CD).

### 1.2. Principios de Orientación a Servicios y Aislamiento de Datos

La nueva arquitectura se rige bajo principios formales de diseño de software y requerimientos de seguridad funcional (Common Criteria):

* **Bajo Acoplamiento (Loose Coupling):** Cada microservicio posee un contexto delimitado (Bounded Context) estricto. La interacción entre fronteras de dominio se realiza de forma asíncrona mediante eventos o de forma síncrona mediante interfaces REST estrictamente tipadas.
* **Autonomía Operativa:** Los microservicios cuentan con ciclos de integración, prueba y despliegue independientes. Las fallas transitorias de un servicio no bloquean la funcionalidad de los componentes adyacentes.
* **Contratos Estandarizados (API First):** Definición formal de interfaces de programación mediante la especificación OpenAPI 3.0 / Swagger, generadas e inspeccionadas automáticamente a través de *drf-spectacular*, garantizando contratos inmutables y predecibles para clientes web y móviles.
* **Reutilización y Componibilidad:** Componentes transversales encapsulados como consumidores de mensajería (auditoría inmutable y notificaciones push) que pueden orquestarse dinámicamente frente a cualquier evento del dominio.
* **Aislamiento Estricto de Datos (Database per Service):** Ningún microservicio puede acceder directamente a los esquemas, tablas o conexiones de base de datos de otro microservicio. Este aislamiento se implementa a nivel de credenciales de conexión restringidas, mitigando fugas laterales de datos y asegurando el principio de mínimo privilegio en la capa de persistencia.

## 2. Resumen Completo del Stack Tecnológico por Componente

| Componente / Capa | Tecnología Seleccionada | Alternativa Validada | Responsabilidad Principal | Requisitos Cubiertos (Web Avanzadas & DSS / CC) |
| :--- | :--- | :--- | :--- | :--- |
| **Frontend Web Administrativo** | Vue.js 3 (Vite + Pinia + Vue Router) | React 18+ (Vite + Zustand + React Router) | Panel para Administrador del Sistema y Administrador Escolar, gestión institucional y visualización de auditoría. | SPA desacoplada, enrutamiento en cliente, optimización Lighthouse (>90), protección XSS mediante sanitización automática, CSP y JWT stateless. |
| **Cliente móvil operativo (objetivo)** | Flutter (Dart) | React Native (Expo) | Aplicación nativa multiplataforma para Padres, Guardias y Cuidadores Fijos; los flujos dependen de APIs publicadas. | *flutter_windowmanager* (FLAG_SECURE contra captura de pantalla RS-24), *mobile_scanner* (decodificación instantánea de QR) y *web_socket_channel* (WSS en tiempo real). |
| **API Gateway / Proxy Inverso** | Caddy v2 | Nginx / Traefik | Enrutamiento perimetral unificado, terminación TLS automática y rate limiting contra denegación de servicio. | Punto de entrada único HTTPS/WSS, enrutamiento hacia `/api/*` y `/ws/*`, mitigación DoS (R4), HSTS, cabeceras seguras (`X-Frame-Options`, `X-Content-Type-Options`). |
| **Backend de Microservicios** | Python 3.12 + Django + Django REST Framework (DRF) | FastAPI + SQLAlchemy | Ejecución de lógica de dominio distribuida, serialización segura y gestión de APIs REST y ASGI. | *drf-spectacular* (OpenAPI 3.0 / Swagger automáticos), *Django Channels* / *Daphne* (servidor ASGI para WebSocket en chat), validación estricta de payloads (`FPT_TDC.1`). |
| **Persistencia por Servicio** | Microsoft SQL Server 2022 Express / Dev | PostgreSQL 16 | Almacenamiento relacional transaccional ACID con 9 bases de datos lógicas independientes. | Aislamiento Database-per-Service (*db_auth*, *db_instituciones*, *db_identidades*, *db_estudiantes*, *db_cuidadores*, *db_retiros*, *db_notificaciones*, *db_chat*, *db_auditoria*), usuarios con principio de mínimo privilegio, cifrado en tránsito (TLS). |
| **Caché y Broker de Conexión** | Redis 7 Alpine | Memcached | Memoria de acceso rápido para control anti-replay de tokens QR dinámicos y backend de canales WebSocket. | Rotación de pases QR cada 30 segundos (RS-29), control anti-repetición $O(1)$ con TTL estricto, capa de transporte pub/sub para Django Channels. |
| **Mensajería y Resiliencia** | RabbitMQ 3 Management + pybreaker | Apache Kafka / Celery | Broker AMQP para mensajería asíncrona (Saga coreografiada) y control de fallos en llamadas HTTP síncronas. | Desacoplamiento de eventos críticos (retiros, pases), patrón Saga para auditoría y notificaciones, tolerancia a fallos mediante Circuit Breaker (*pybreaker*). |
| **Almacenamiento Cifrado (Object Storage)** | MinIO (Docker) / AWS S3 o Cloudflare R2 | Ceph / Google Cloud Storage | Almacenamiento seguro de evidencias fotográficas tomadas durante las entregas en puerta. | API compatible con AWS S3 (*boto3*). Cifrado simétrico autenticado Fernet AES-CBC/HMAC-SHA256 (`FCS_COP.1`). Base de datos almacena únicamente metadatos (*foto_key*). |
| **Servicios Externos** | Firebase Cloud Messaging (FCM) + Brevo SMTP / Gmail | Amazon SNS / SendGrid | Notificación push nativa a dispositivos móviles y despacho de correos transaccionales TLS. | Alertas push sin datos sensibles personales (`FDP_ETC.2`). Correos de recuperación con tokens de un solo uso mediante canales seguros SMTP sobre TLS. |
| **Observabilidad y Salud** | Prometheus + Grafana + Endpoints `/health` | Elastic Stack (ELK) / Datadog | Recolección de métricas de telemetría operativa, paneles visuales de rendimiento y bitácoras estructuradas. | Integración con *django-prometheus* (monitoreo de latencia y tasas de error HTTP), tableros Grafana, logs estructurados JSON sanitizados sin credenciales (`FAU_GEN.1`). |
| **Contenerización y CI/CD** | Docker Compose + GitHub Actions | Podman + GitLab CI | Empaquetamiento desacoplado en contenedores y automatización de pruebas y compilación continua. | Un Dockerfile optimizado por microservicio, pipeline automatizado de validación con *pytest*, linters de seguridad (*bandit*) y compilación de imágenes para despliegue Cloud. |

## 3. Arquitectura de los 9 Microservicios y Distribución de las 26 Tablas

El modelo relacional global está compuesto por **26 tablas**, distribuidas en nueve microservicios por responsabilidad de dominio. El número de tablas por servicio no es un criterio de diseño ni una cuota. Las transacciones ACID solo abarcan datos propiedad de un mismo servicio. En `ms-retiros`, `EvidenciaHuerfana` y `AvisoPendiente` son colas operativas y no entran en esas 26.

```text
+---------------------------------------------------------------------------------------------------------------------------------------------------+
|                                                             CADDY (API GATEWAY / WSS)                                                             |
+---------------------------------------------------------------------------------------------------------------------------------------------------+
       |                  |                   |                 |                 |                  |                   |               |          |
       v                  v                   v                 v                 v                  v                   v               v          v
+--------------+  +-----------------+  +--------------+  +--------------+  +---------------+  +--------------+  +-----------------+  +--------+  +---------+
|   ms-auth    |  |ms-instituciones |  |ms-identidades|  |ms-estudiantes|  | ms-cuidadores |  |  ms-retiros  |  |ms-notificaciones|  |ms-chat |  |ms-audit.|
|   db_auth    |  |db_instituciones |  |db_identidades|  |db_estudiantes|  | db_cuidadores |  |  db_retiros  |  |db_notificaciones|  |db_chat |  |db_audit |
|   3 Tablas   |  |    3 Tablas     |  |   3 Tablas   |  |   2 Tablas   |  |   4 Tablas    |  |   4 Tablas   |  |    2 Tablas     |  |4 Tablas|  | 1 Tabla |
+--------------+  +-----------------+  +--------------+  +--------------+  +---------------+  +--------------+  +-----------------+  +--------+  +---------+
       |                                                                                             |                   ^               ^          ^
       |                                                                                             +--[ RabbitMQ ]-----+---------------+----------+
       +---------------------------------------------------------------------------------------------+
```

### 3.1. MS 1: `ms-auth` (Servicio de Identidad y Autenticación)

* **Base de Datos Asignada:** `db_auth` (Usuario de BD: `usr_auth`)
* **Tablas (3):**
  1. `Usuario`: Identificador primario `bigint` (consistente con el ER), email, contraseña hash, secret TOTP (2FA), último paso TOTP aceptado (cada código sirve una vez), estado de bloqueo, intentos fallidos acumulados y vencimiento de contraseña temporal.
  2. `TokenRecuperacion`: Token criptográfico unívoco, `usuario_id`, vigencia temporal, estado de utilización.
  3. `AvisoPendiente`: `cuenta.bloqueada` guardado hasta que RabbitMQ lo recibe. El cuerpo es JSON y solo lleva ids.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * **RS-01:** Derivación de contraseñas con Argon2id (`FCS_COP.1`): al menos 19 MiB, 2 iteraciones y paralelismo 1 (`m=19456`, `t=2`, `p=1`). No hay caducidad periódica de la clave elegida.
  * **RS-02:** Detección de anomalías de ingreso y bloqueo temporal de 15 minutos (o definitivo por administración) tras **3 intentos fallidos consecutivos** de autenticación (`FIA_AFL.1`).
  * **RS-03:** Factor doble de autenticación (2FA) obligatorio basado en TOTP (RFC 6238). El secreto se muestra una sola vez al enrolar.
  * **RS-07:** Generación y validación de tokens de recuperación de credenciales de un solo uso (*Single-Use Tokens*) con expiración de 15 minutos e invalidación inmediata tras consumo.
  * Emisión de tokens JSON Web Tokens (JWT) firmados asimétricamente (algoritmo RS256 con clave privada) para autorización stateless en el resto del ecosistema.

### 3.2. MS 2: `ms-instituciones` (Servicio de Gestión Institucional y Accesos Físicos)

* **Base de Datos Asignada:** `db_instituciones` (Usuario de BD: `usr_instituciones`)
* **Tablas (3):**
  1. `Institucion`: Entidad educativa raíz, RUC único, configuración de zona horaria (por defecto `America/Guayaquil`) y días de retención de evidencia fotográfica de entrega (90 por defecto).
  2. `Curso`: Grado, paralelo y nivel escolar asociados a una institución.
  3. `Puerta`: Puntos físicos de acceso y control perimetral para evacuación vehicular o peatonal.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * Catálogo raíz multi-tenant referenciado por identificadores inmutables (`institucion_id`, `curso_id`, `puerta_id`) por el resto de los microservicios.
  * Eliminación de la tabla `TokenVerificacion`: la institución y la cuenta del Administrador Escolar quedan pendientes hasta la aprobación explícita del Administrador del Sistema. Al aprobarse, la cuenta se activa con las credenciales definidas en el formulario; no se verifica el correo previamente.

### 3.3. MS 3: `ms-identidades` (Servicio de Perfiles Civiles y Membresías Institucionales)

* **Base de Datos Asignada:** `db_identidades` (Usuario de BD: `usr_identidades`)
* **Tablas (3):**
  1. `PerfilPersona`: Datos civiles de personas con cuenta (cédula/identificación, nombres, apellidos y teléfono), asociados a `Usuario`. No se crea perfil para cuidadores temporales.
  2. `MembresiaInstitucion`: Asignación formal por institución para Administrador Escolar, Guardia, Padre y Cuidador Fijo; incluye la puerta asignada al Guardia. El Administrador del Sistema es global y no tiene membresía escolar.
  3. `AvisoPendiente`: `membresia.desactivada` guardado hasta que RabbitMQ lo recibe, una copia para `auth.revocaciones` y otra para `retiros.revocaciones`. El cuerpo es JSON y solo lleva ids. Es otra tabla, en otra base, que la de `ms-auth`.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * Gestión de Control de Acceso Basado en Roles (RBAC - `FMT_SMR.1`) y aislamiento multi-tenant por membresía institucional.
  * Principio de separación de cuentas: el registro de credenciales de autenticación (`db_auth`) permanece desacoplado de las identidades civiles y laborales (`db_identidades`).
  * Tras aprobar la autorización de un cuidador fijo, el sistema crea su cuenta con el correo proporcionado por el padre y una contraseña temporal de cambio obligatorio. Los cuidadores temporales no tienen cuenta ni membresía.

### 3.4. MS 4: `ms-estudiantes` (Servicio de Padrón Estudiantil y Custodia Legal)

* **Base de Datos Asignada:** `db_estudiantes` (Usuario de BD: `usr_estudiantes`)
* **Tablas (2):**
  1. `Estudiante`: Alumno registrado, `institucion_id`, `curso_id`, estado activo y `foto_key` de su documento de identidad. Esa foto la entrega el padre en el colegio, la sube el Administrador Escolar y se guarda cifrada en MinIO/S3. No hay código de matrícula.
  2. `RelacionPadreEstudiante`: Vínculo vigente entre el perfil del padre y el estudiante. No guarda parentesco.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * El Administrador Escolar administra los vínculos padre-estudiante y las autorizaciones parentales por estudiante.
  * Aislamiento de identificadores y almacenamiento seguro de imágenes de menores, evitando persistir datos biométricos en tablas relacionales.

### 3.5. MS 5: `ms-cuidadores` (Servicio de Autorización de Cuidadores y Restricciones)

* **Base de Datos Asignada:** `db_cuidadores` (Usuario de BD: `usr_cuidadores`)
* **Tablas (5):**
  1. `Cuidador`: Clasificación (`FIJO` | `TEMPORAL`). El fijo referencia `PerfilPersona`. El temporal no tiene cuenta ni perfil. Los dos conservan nombres, apellidos, número de documento y `foto_documento_key` cifrada. Esa foto la sube el padre y solo se acepta PNG de hasta 5 MB. No se solicita correo ni teléfono al temporal. `es_titular` identifica el pase del propio padre, no crea otra cuenta y usa la foto que el colegio cargó en `PerfilPersona`.
  2. `AutorizacionCuidador`: Vínculo entre un cuidador y un estudiante. El fijo lo registra el padre y lo aprueba o rechaza el Administrador Escolar; dura hasta revocación. El temporal lo activa el padre, con `fecha_inicio` y `fecha_fin` de 1 a 7 días, sin aprobación previa.
  3. `PropuestaFijo`: Datos con los que cada padre registró a un fijo (nombres, correo cifrado y su huella HMAC). Si difieren de los válidos queda en `CONFLICTO`, con su foto, hasta que el Administrador Escolar la resuelva.
  4. `PersonaBloqueada`: Registro de impedimentos de retiro y medidas cautelares judiciales o administrativas.
  5. `AvisoPendiente`: Outbox de `autorizacion.revocada`. Se guarda en la misma transacción que la revocación y `ms-cuidadores-worker` lo reenvía a `retiros.revocaciones` hasta que RabbitMQ lo recibe. Solo lleva ids.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * **RS-25:** Firma criptográfica de autorizaciones delegadas mediante HMAC-SHA256, con claves fuera de la base de datos.
  * **Suplantación de un fijo:** con un conflicto abierto no se crea la cuenta. Si la cuenta ya existe, solo se bloquea la solicitud del padre cuyos datos difieren. Al padre no se le informa del conflicto. Lo resuelve el Administrador Escolar con `step_up` y queda en auditoría.
  * **RS-26:** Máximo de 5 autorizaciones aprobadas y vigentes por estudiante; solicitudes pendientes no ocupan cupo. Padre y Administrador Escolar pueden revocar una autorización específica. Si se revoca una autorización incluida en un QR grupal, se invalida el QR completo y se puede emitir otro solo con los hermanos que sigan autorizados.

### 3.6. MS 6: `ms-retiros` (Servicio de Operaciones de Retiro y Despacho)

* **Base de Datos Asignada:** `db_retiros` (Usuario de BD: `usr_retiros`)
* **Tablas (4):**
  1. `SesionSalida`: Sesión del QR dinámico de un padre o cuidador fijo. No guarda la puerta ni la jornada del guardia; esa jornada vive en `MembresiaInstitucion`.
  2. `PaseQR`: Token opaco. El QR muestra el token y la base guarda `hash_token`. Estático para temporales, válido cada día del rango hasta la hora de salida más la holgura. Dinámico para el padre y el fijo: rota cada 30 segundos y, en salida normal, se puede abrir hasta la hora de salida más la holgura, que es su vencimiento. La salida anticipada solo se genera antes de la hora de salida y vence a los minutos que configuró el plantel (`duracion_anticipada_minutos`, 20 por defecto).
  3. `PaseEstudiante`: Asocia los estudiantes incluidos en un QR grupal a sus autorizaciones individuales. Solo se agrupan hermanos del mismo padre con la misma hora de salida. El proceso `ms-retiros-worker` anula los pases al bloquear la cuenta, dar de baja la membresía o revocar la autorización.
  4. `Retiro`: Evento individual de entrega por estudiante. Unicidad por pase, estudiante y día local, y también por estudiante y día local. El QR estático es la misma fila cada día, así que cada día puede tener su entrega. Guarda `foto_entrega_key` y `fecha_hora`.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * **RS-29:** El QR dinámico del padre y del cuidador fijo rota cada 30 segundos en Redis. El primer escaneo válido del día consume ese día; una lectura inicia el retiro y se registra una fila `Retiro` por cada estudiante entregado. Se permite entrega parcial; los estudiantes pendientes requieren otro pase ese día. Hermanos con horas de salida distintas requieren pases separados. El estático temporal vuelve a servir al día siguiente dentro de su rango.
  * La autorización de un cuidador fijo permanece vigente hasta revocarse. La temporal cubre los días elegidos, una salida por día. `RECHAZADO` es una solicitud fija no aprobada; `REVOCADO`, un permiso cancelado. El Administrador Escolar aprueba o rechaza solo al fijo; el padre activa al temporal. El padre y el Administrador Escolar pueden revocar.
  * Un estudiante solo puede tener un retiro por día local, aunque se usen pases distintos. El día se calcula con la zona horaria configurada para la institución.
  * Todas las imágenes se cifran con Fernet antes de almacenarse. La foto del documento del fijo y del temporal se conserva mientras exista una autorización pendiente o vigente y se elimina cuando todas se rechazan, revocan o completan. La foto del estudiante se elimina al inactivarlo. La evidencia de entrega se configura por institución, de 30 a 365 días y 90 por defecto; solo el padre vinculado y el Administrador Escolar pueden verla. El Administrador del Sistema no accede a evidencia operativa.
  * El contenido del QR es un token opaco. Una cámara común muestra esa cadena. Nombres, números de documento y fotos del documento, de quien retira y del estudiante, solo los devuelve `POST /api/v1/retiros/validar/` a un `GUARDIA` autenticado. Esa respuesta no incluye teléfono, correo ni dirección. Tres QR inválidos en 10 minutos en la misma puerta avisan al colegio; cinco, también al administrador del sistema.

### 3.7. MS 7: `ms-notificaciones` (Servicio de Alertas y Notificaciones Push)

* **Base de Datos Asignada:** `db_notificaciones` (Usuario de BD: `usr_notificaciones`)
* **Tablas (2):**
  1. `Notificacion`: Histórico de alertas emitidas (tipo, título, cuerpo sanitizado, fecha y estado de lectura).
  2. `DispositivoFCM`: Tokens de Firebase Cloud Messaging registrados por `usuario_id` para despacho push móvil.
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * Consumo asíncrono de eventos de dominio desde RabbitMQ (`retiro.confirmado`, `pase.emitido`, alertas de seguridad) para generar alertas persistentes y despachar notificaciones Push hacia Firebase Cloud Messaging (FCM).
  * **FDP_ETC.2:** Las cargas útiles de notificaciones enviadas a plataformas externas (FCM/APNs) contienen únicamente descriptores de alerta generales, sin nombres, identificadores personales ni detalles sensibles de los menores.
  * Canal de entrega de alertas hacia los clientes autenticados y consulta paginada de historial con marcación de lectura por usuario.

### 3.8. MS 8: `ms-chat` (Servicio de Mensajería Institucional en Tiempo Real)

* **Base de Datos Asignada:** `db_chat` (Usuario de BD: `usr_chat`)
* **Tablas (4):**
  1. `SalaChat`: Sala de mensajería bidireccional vinculada a una institución o conversación privada.
  2. `SalaParticipante`: Miembros asignados a una sala de chat.
  3. `MensajeChat`: Carga útil del mensaje, emisor, estampa de tiempo y retención controlada (90 días).
  4. `LecturaMensajeChat`: Confirmación de lectura por participante (`mensaje_id`, `usuario_id`, `leido_en`).
* **Responsabilidades de Seguridad y Reglas de Negocio:**
  * Canal de comunicación full-duplex sobre WebSockets seguros (WSS) ejecutado sobre servidor ASGI (*Django Channels / Daphne*), autenticado mediante JWT RS256 en el primer mensaje JSON. El token no va en la URL. Si no llega en 5 segundos, la conexión cierra con `4001`. El transporte de salas usa Redis Pub/Sub.
  * Persistencia transaccional de mensajería con sanitización de entrada contra XSS y política de retención controlada. El `ADMIN_SISTEMA` no accede a chats operativos escolares.

### 3.9. MS 9: `ms-auditoria` (Servicio de Bitácora Inmutable y No Repudio)

* **Base de Datos Asignada:** `db_auditoria` (Usuario de BD: `usr_auditoria`)
* **Tablas (1):**
  1. `EventoAuditoria`: Identificador autoincremental secuencial estricto, estampa de tiempo UTC, `usuario_id` actuante, IP de origen, tipo de evento, detalle técnico en formato JSON, `hash_anterior` (SHA-256) y `hash_propio` (SHA-256).
* **Responsabilidades de Seguridad y Reglas de Negocio:**
* **RS-19, RS-20, RS-21:** Implementación de una bitácora inmutable de solo-adición (*Append-Only*). Cada nuevo registro computa su hash SHA-256 antes del `INSERT`, sin un `UPDATE` posterior. La preimagen incluye institución, secuencia, fecha, actor, categoría, tipo, resultado, IP, detalle y el hash anterior:

$$
\text{hash\_propio} = \text{SHA256}(\text{institucion\_id} + \text{secuencia} + \text{fecha.isoformat()} + \text{actor\_id} + \text{categoria} + \text{tipo} + \text{resultado} + \text{ip\_origen} + \text{detalle\_json} + \text{hash\_anterior})
$$

  * Garantía de integridad referencial criptográfica (Blockchain liviano/Hash-chain): cualquier alteración manual de filas históricas invalida toda la cadena posterior, evidenciando intentos de alteración interna.
  * Operación desacoplada: el microservicio funciona primordialmente como un consumidor de eventos RabbitMQ, evitando impacto en la latencia de las peticiones críticas de los demás microservicios.

## 4. Configuración Práctica y Sin Sobrecarga de los 9 Microservicios

Para asegurar que una arquitectura de nueve microservicios sea gestionable por el equipo sin fricción operativa, se han diseñado mecanismos específicos de simplificación y desacoplamiento.

### 4.1. Estructura Multi-Repositorio de la Organización GitHub

El ecosistema completo se organiza bajo la organización de GitHub `SW-SEGURO-APP-PRETIRO`, distribuido en tres repositorios públicos independientes para garantizar aislamiento de responsabilidades y pipelines de CI/CD desacoplados:

```text
github.com/SW-SEGURO-APP-PRETIRO/
├── retiro-backend-api/                [Estructura objetivo: microservicios Django + Gateway + BD]
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── gateway/
│   │   └── Caddyfile                  [API Gateway perimetral HTTPS/WSS]
│   ├── shared/                        [Librería compartida: JWT validator, event bus]
│   │   ├── jwt_auth.py
│   │   └── event_bus.py
│   ├── services/                      [Objetivo: 9 microservicios; actualmente existen 2]
│   │   ├── ms-auth/                   [Identidad, Argon2id, TOTP, emisión RS256]
│   │   ├── ms-instituciones/          [Instituciones, cursos, puertas físicas]
│   │   ├── ms-identidades/            [Perfiles civiles únicos, membresías y roles RBAC]
│   │   ├── ms-estudiantes/            [Padrón escolar, custodia legal y fotos en S3/MinIO]
│   │   ├── ms-cuidadores/             [Cuidadores fijos/temporales, HMAC, listas de bloqueo]
│   │   ├── ms-retiros/                [Pases QR rotativos 30s, atomicidad ACID en puerta, MinIO]
│   │   ├── ms-notificaciones/         [Consumidor RabbitMQ, historial alertas, FCM]
│   │   ├── ms-chat/                   [Django Channels, WebSockets WSS, salas y presencia]
│   │   └── ms-auditoria/              [Consumidor RabbitMQ, hash-chain inmutable]
│   ├── sql-init/
│   │   └── init-databases.sql         [Aislamiento de las 9 DBs en SQL Server]
│   └── .github/workflows/ci.yml       [Pipeline pruebas automáticas con pytest]
├── retiro-admin-web/                  [Frontend Administrativo Web]
│   ├── src/                           [Propuesto: Vue.js 3 + Vite + Pinia + Vue Router]
│   ├── Dockerfile                     [Propuesto: servidor estático]
│   ├── configuración por ambiente     [Pendiente de definir]
│   └── .github/workflows/             [Pendiente]
└── retiro-mobile-app/                  [Cliente Flutter propuesto; aún sin aplicación]
    ├── lib/                           [Propuesto: flujos de Padres, Guardias y Cuidador Fijo]
    ├── pubspec.yaml                   [Pendiente]
    ├── android/app/build.gradle       [Pendiente]
    └── .github/workflows/             [Pendiente]
```

La articulación entre los tres repositorios en desarrollo y producción se basa en tres pilares:

* **Contratos de Interfaz Estandarizados (OpenAPI 3.0):** El backend expone esquemas OpenAPI mediante *drf-spectacular*, permitiendo a los repositorios de frontend web y móvil tipar sus llamadas HTTP y DTOs de forma rigurosa y predecible.
* **Punto de Entrada Unificado con Caddy:** Tanto la SPA web como la app móvil dirigen todo su tráfico hacia el API Gateway perimetral, evitando exponer microservicios internos directamente a Internet.
* **Parametrización por Entorno:** El cambio entre entorno local (`localhost`) y producción se gestiona exclusivamente mediante variables de entorno (`.env`), desacoplando el código de la infraestructura anfitriona.

### 4.2. Validación de Tokens JWT Stateless y Librería Compartida

Para erradicar la saturación sobre `ms-auth`, se descartan las llamadas síncronas de validación de tokens en cada petición HTTP entrante. En su lugar:

* `ms-auth` firma los JWT utilizando su clave privada (RSA-256).
* Los microservicios restantes (`ms-instituciones`, `ms-identidades`, `ms-estudiantes`, `ms-cuidadores`, `ms-retiros`, etc.) incorporan un módulo compartido (`shared/jwt_auth.py`) que valida la firma de manera local e instantánea en memoria. La clave pública va montada como secreto o volumen de solo lectura: el proceso la lee de `JWT_PUBLIC_KEY_PATH` y la carga en el setting `JWT_PUBLIC_KEY`. No hay un segundo origen. Las llaves no se versionan y `.gitignore` las cubre.
* Esta validación descentralizada otorga autonomía total y una latencia de verificación cercana a $0\text{ ms}$.

### 4.3. Operación Ultra-Ligera de `ms-auditoria`

Al requerir una sola entidad relacional (`EventoAuditoria`), `ms-auditoria` no expone endpoints pesados de escritura que sobrecarguen la red HTTP:

* Se ejecuta como un microproceso asíncrono que consume continuamente la cola `audit.events` de RabbitMQ.
* Cuando un microservicio ejecuta una acción relevante, emite un mensaje JSON al bus y continúa su ejecución de inmediato.
* `ms-auditoria` toma el mensaje en segundo plano, extrae el último hash registrado y efectúa el cálculo criptográfico antes de persistir la fila.
* **Objetivo RS-21:** exponer lectura paginada, con el Administrador Escolar limitado a su institución y el Administrador del Sistema limitado a eventos técnicos/globales.
* **Estado implementado:** `AuditoriaListView` limita al Administrador Escolar a eventos `OPERATIVA` de su institución. `ADMIN_SISTEMA` solo consulta eventos `TECNICA` de cualquier institución y eventos globales (`institucion_id = 0`); las pruebas cubren ambos filtros.

### 4.4. Consolidación de Base de Datos para Desarrollo y Pruebas

Levantar nueve motores de base de datos SQL Server consumiría una cantidad prohibitiva de memoria RAM, haciendo inviable el desarrollo en entornos estándar. La solución implementada consiste en instanciar **un único contenedor SQL Server 2022**, configurando nueve bases de datos lógicas aisladas mediante el script `init-databases.sql`:

```sql
-- Creación de 9 bases de datos independientes
CREATE DATABASE db_auth;
CREATE DATABASE db_instituciones;
CREATE DATABASE db_identidades;
CREATE DATABASE db_estudiantes;
CREATE DATABASE db_cuidadores;
CREATE DATABASE db_retiros;
CREATE DATABASE db_notificaciones;
CREATE DATABASE db_chat;
CREATE DATABASE db_auditoria;
GO

-- Creación de 9 logins y usuarios con privilegios confinados por base de datos
CREATE LOGIN usr_auth WITH PASSWORD = 'AuthSecurePass2026!';
USE db_auth; CREATE USER usr_auth FOR LOGIN usr_auth; ALTER ROLE db_owner ADD MEMBER usr_auth; GO

CREATE LOGIN usr_instituciones WITH PASSWORD = 'InstSecurePass2026!';
USE db_instituciones; CREATE USER usr_instituciones FOR LOGIN usr_instituciones; ALTER ROLE db_owner ADD MEMBER usr_instituciones; GO

CREATE LOGIN usr_identidades WITH PASSWORD = 'IdentSecurePass2026!';
USE db_identidades; CREATE USER usr_identidades FOR LOGIN usr_identidades; ALTER ROLE db_owner ADD MEMBER usr_identidades; GO

CREATE LOGIN usr_estudiantes WITH PASSWORD = 'EstudSecurePass2026!';
USE db_estudiantes; CREATE USER usr_estudiantes FOR LOGIN usr_estudiantes; ALTER ROLE db_owner ADD MEMBER usr_estudiantes; GO

CREATE LOGIN usr_cuidadores WITH PASSWORD = 'CuidSecurePass2026!';
USE db_cuidadores; CREATE USER usr_cuidadores FOR LOGIN usr_cuidadores; ALTER ROLE db_owner ADD MEMBER usr_cuidadores; GO

CREATE LOGIN usr_retiros WITH PASSWORD = 'RetirosSecurePass2026!';
USE db_retiros; CREATE USER usr_retiros FOR LOGIN usr_retiros; ALTER ROLE db_owner ADD MEMBER usr_retiros; GO

CREATE LOGIN usr_notificaciones WITH PASSWORD = 'NotifSecurePass2026!';
USE db_notificaciones; CREATE USER usr_notificaciones FOR LOGIN usr_notificaciones; ALTER ROLE db_owner ADD MEMBER usr_notificaciones; GO

CREATE LOGIN usr_chat WITH PASSWORD = 'ChatSecurePass2026!';
USE db_chat; CREATE USER usr_chat FOR LOGIN usr_chat; ALTER ROLE db_owner ADD MEMBER usr_chat; GO

CREATE LOGIN usr_auditoria WITH PASSWORD = 'AuditSecurePass2026!';
USE db_auditoria; CREATE USER usr_auditoria FOR LOGIN usr_auditoria; ALTER ROLE db_owner ADD MEMBER usr_auditoria; GO
```

Con este esquema, el motor unificado de SQL Server consume únicamente **$\sim 2\text{ GB}$ de memoria RAM** en total, preservando al 100% el aislamiento estricto de credenciales y esquemas (Database-per-Service).

### 4.5. Flujo Operativo Integral: Retiro y Despacho en Puerta

```text
[Guardia]       [Caddy Gateway]      [ms-retiros]         [ms-cuidadores]     [ms-estudiantes]    [ms-instit.]     [RabbitMQ]     [ms-auditoria]  [ms-notif/chat]
    |                  |                  |                      |                   |                  |               |               |               |
    |-- POST validar ->|                  |                      |                   |                  |               |               |               |
    |                  |-- Proxy Pass --->|                      |                   |                  |               |               |               |
    |                  |                  |-- PyBreaker: Valid -->|                   |                  |               |               |               |
    |                  |                  |<-- 200 OK (Autoriz) -|                   |                  |               |               |               |
    |                  |                  |-- PyBreaker: Custodia/Vigencia ---------->|                  |               |               |               |
    |                  |                  |<-- 200 OK (Estudiante Válido) -----------|                  |               |               |               |
    |                  |                  |-- PyBreaker: Puerta Activa -------------------------------->|               |               |               |
    |                  |                  |<-- 200 OK (Puerta Habilitada) ------------------------------|               |               |               |
    |                  |                  |-- [Verifica Anti-Replay Redis 30s]                                          |               |               |
    |                  |                  |-- POST /retiros/ sube evidencia cifrada a MinIO                             |               |               |
    |                  |                  |-- [Persiste Retiro en db_retiros]                                           |               |               |
    |                  |                  |-- Encola retiro.confirmado; si RabbitMQ no responde, se reintenta           |               |               |
    |                  |                  |                                                                             |-- Audit Event>|               |
    |<-- 201 Created --|<-- Retorna 201 --|                                                                             |               |-- [HashChain] |
    |                  |                  |                                                                             |-- Push/WSS ------------------>|
```

1. **Petición Perimetral:** El guardia escanea el QR desde la app móvil. La petición `POST /api/v1/retiros/validar/` viaja cifrada con TLS al API Gateway (Caddy), el cual valida cabeceras, aplica rate limiting y redirige el tráfico a `ms-retiros`.
2. **Validación y Circuit Breaker:** `ms-retiros` valida el JWT localmente. Para contrastar la vigencia operativa, consulta a `ms-cuidadores` (autorización y lista `PersonaBloqueada`), `ms-estudiantes` (estado del estudiante) y `ms-instituciones` (estado de puerta asignada). Estas llamadas pueden usar `pybreaker`; si falla una validación necesaria para la seguridad, el retiro se deniega de forma segura (fail closed), nunca se aprueba por degradación.
3. **Consumo y persistencia:** `POST /api/v1/retiros/validar/` consume el QR y no escribe `Retiro`. El guardia confirma después, con `POST /api/v1/retiros/`, qué estudiantes fueron entregados. Hay una fila por estudiante y una foto cifrada con Fernet por cada uno, en MinIO. Quien no va en esa confirmación puede salir el mismo día con otro pase. El QR dinámico no se reutiliza. El estático sí, al día siguiente, y esa confirmación deja otra fila. La unicidad es pase/estudiante/día y estudiante/día local.
4. **Publicación de eventos asíncronos:** Al confirmar la entrega, `ms-retiros` guarda `retiro.confirmado` en la misma transacción. Lo publica al confirmarse y, si RabbitMQ no responde, un proceso aparte lo reintenta con el mismo `event_id`. Así no se pierden la auditoría ni el aviso si el proceso cae entre la escritura y el envío. El cuerpo lleva identificadores y la frase genérica de la bandeja; en auditoría también categoría, resultado e IP. El aviso de la entrega va a la cuenta del padre que pidió la autorización, aunque retire otra persona. `pase.emitido` va a quien pidió el QR. Si ese perfil ya no es un padre activo del plantel, queda la auditoría y no se encola el aviso. El texto del push lo arma `ms-notificaciones`.
5. **Procesamiento Desacoplado:**
   * `ms-auditoria` consume el mensaje desde su cola, computa el hash SHA-256 encadenado y lo registra de forma inmutable en `db_auditoria`.
   * `ms-notificaciones` consume el mensaje para despachar una alerta push inmediata mediante Firebase Cloud Messaging al dispositivo de la cuenta que pidió el pase (el padre en el titular y en el temporal; el fijo, si el QR lo pidió él). `ms-chat` gestiona en paralelo los eventos de mensajería y salas WSS en tiempo real de la institución.

## 5. Propuesta de despliegue para pruebas en clase (finales de enero de 2027)

Esta sección es una propuesta de planificación, no infraestructura desplegada ni una garantía de costo cero. Las cuotas, precios, disponibilidad regional y condiciones de los proveedores deben verificarse de nuevo antes de elegir o aprovisionar servicios.

### 5.1. El Problema del Límite de 30 Días y Estrategia de Activación Escalonada

Algunos proveedores ofrecen créditos promocionales o pruebas con vigencia limitada. Como ejemplo fechado, una prueba de 30 días activada el 7 de diciembre de 2026 vencería alrededor del 6 de enero de 2027, antes de las pruebas en clase previstas para finales de enero de 2027 (fecha estimada, sujeta al calendario académico oficial). Esta fecha de ejemplo no representa la fecha actual de revisión.

Para eludir este riesgo crítico de indisponibilidad prematura, el equipo adopta una estrategia técnica estricta basada en dos directrices:

* **Priorización de Niveles Perpetuamente Gratuitos (Always Free):** Se privilegian plataformas con cupo permanente ilimitado en el tiempo (como Oracle Cloud Always Free, Cloudflare Pages, Cloudflare R2 y Upstash), que no dependen de cuentas con caducidad mensual.
* **Ventana de Activación Escalonada:** Todo el desarrollo activo y testing unitario/integración transcurre en Docker Compose local hasta la última semana de diciembre de 2026. Los aprovisionamientos de cuentas temporales o AWS Free Tier (cuya duración es de 12 meses completos) se programan estratégicamente entre el 28 de diciembre y principios de enero, cubriendo la totalidad de enero de 2027 con amplio margen de seguridad.

### 5.2. Comparativa de Arquitecturas 100% Gratuitas para Pruebas Concurrentes en Clase

A continuación se detallan y contrastan las tres opciones evaluadas para soportar a todo el curso interactuando en simultáneo desde sus laptops y teléfonos móviles personales:

| Arquitectura | Cómputo & Backend | Base de Datos & Almacenamiento | Frontend & Red | Ventajas para Prueba en Vivo |
| :--- | :--- | :--- | :--- | :--- |
| **Alternativa 1 (Recomendada): Nube Todo-en-Uno Sin Caducidad** | Oracle Cloud Always Free: VM Ampere A1 ARM (4 OCPUs, 24 GB RAM). Corre los 9 microservicios Django, Redis y RabbitMQ con holgura extrema. | SQL Server 2022 en Docker (2 GB RAM) + Cloudflare R2 (10 GB gratis de por vida, compatible con S3/boto3 para fotos cifradas). | Frontend Vue.js en la misma VM o en Cloudflare Pages. Dominio DuckDNS + Caddy (certificados automáticos HTTPS/WSS Let's Encrypt). | Cero riesgo de vencimiento. 24 GB de RAM permiten que decenas de compañeros emitan pases y lean QRs simultáneamente sin degradación de memoria. |
| **Alternativa 2: Ecosistema AWS Free Tier 12 Meses** | AWS EC2 (instancia `t3.micro` o `t4g.small`, 1-2 GB RAM) con los microservicios backend y RabbitMQ. | AWS RDS SQL Server Express (`db.t3.micro`, 20 GB gratis por 12 meses) + Amazon S3 (5 GB gratis 12 meses) para evidencias. | `retiro-admin-web` desacoplado en Cloudflare Pages / Vercel (gratis sin consumo de EC2). DuckDNS + Caddy en EC2. | Duración de 12 meses (no vence en enero). Al derivar la BD a RDS y el frontend a Pages, el EC2 no colapsa por memoria RAM. |
| **Alternativa 3: Híbrido Multi-Plataforma con Cloudflare Tunnel** | Docker Compose en laptop anfitriona de alto rendimiento o VM universitaria, expuesto mediante daemon `cloudflared` (Cloudflare Tunnel). | SQL Server 2022 local + Cloudflare R2 para fotos + Upstash Redis (10k comandos/día gratis) o Redis local. | `retiro-admin-web` en Cloudflare Pages. Túnel `cloudflared` provee dominio público HTTPS/WSS con protección anti-DDoS de Cloudflare. | Plan de contingencia infalible si falla la verificación de tarjeta de crédito. Habilita acceso global inmediato en 5 minutos para celulares y laptops. |

### 5.3. Metodología de Pruebas en Vivo para la Clase (Web + Móvil + Tiempo Real)

Para que docentes y alumnos participen activamente en la demostración práctica interactuando en tiempo real, se implementará el siguiente flujo operativo:

* **Acceso Web Administrativo Universal:** El frontend `retiro-admin-web` estará desplegado públicamente bajo HTTPS (ejemplo: `https://admin-retiro-epn.pages.dev` o subdominio DuckDNS). Cualquier integrante del aula podrá iniciar sesión desde su navegador móvil o de escritorio como Administrador del Sistema o Administrador Escolar, consultando la bitácora inmutable en tiempo real.
* **Infraestructura de Conexión Segura (HTTPS y WSS):** El backend `retiro-backend-api` proporcionará endpoints TLS y túneles WebSocket seguros (`wss://api-retiro-epn.duckdns.org/ws/...`). Esto elimina bloqueos de contenido mixto en navegadores y asegura el funcionamiento fluido del chat institucional y alertas en vivo.
* **Distribución del APK Móvil para Pruebas Cruzadas:** El pipeline de CI/CD en `SW-SEGURO-APP-PRETIRO/retiro-mobile-app` compilará el instalable optimizado `flutter build apk --release` vinculado a la URL pública de producción, publicándolo en la sección de Releases de GitHub. Durante la clase, los compañeros descargarán el archivo APK en sus dispositivos Android para asumir roles de Padre y Guardia Escolar, permitiendo escanear códigos QR dinámicos entre dos celulares con planes de datos móviles independientes.
* **Servicios Transaccionales Complementarios:** Se integran el plan gratuito Spark de Firebase Cloud Messaging (FCM) para el envío inmediato de notificaciones push de retiro a los celulares y Brevo SMTP (300 envíos/día gratuitos) para el envío de correos de recuperación de credenciales con tokens de un solo uso.

### 5.4. Cronograma de Hitos de Implementación hacia Finales de Enero 2027

| Período / Hito | Actividades Técnicas Principales | Entregable Operativo | Control de Riesgo & Seguridad |
| :--- | :--- | :--- | :--- |
| **7 dic – 27 dic 2026** (Desarrollo local en Docker) | Desarrollo funcional de los 3 repositorios en entorno local Docker Compose (9 microservicios Django, SQL Server con 9 DBs lógicas, Redis, RabbitMQ, MinIO). Creación de cuentas perpetuas gratuitas (Firebase FCM, Brevo SMTP, DuckDNS, Cloudflare). | Entorno local completamente estable con tests automáticos en GitHub Actions. Cero consumo de suscripciones de 30 días. | Mitigación total de caducidad anticipada. Verificación de hashing Argon2id, JWT RS256 y pases QR efímeros en Redis. |
| **28 dic 2026 – 3 ene 2027** (Aprovisionamiento Nube) | Creación de instancia Oracle Cloud Always Free (Ampere ARM 24 GB) o activación de cuenta AWS Free Tier (12 meses). Despliegue de `retiro-admin-web` en Cloudflare Pages / Vercel. | Servidor en la nube listo y configurado; SPA administrativa accesible bajo URL pública HTTPS con Lighthouse > 90. | Configuración perimetral de firewall (grupos de seguridad), exposición de puertos estrictamente necesarios (80/443). |
| **4 ene – 14 ene 2027** (Despliegue Backend & Pruebas) | Levantamiento de `retiro-backend-api` en la nube con Caddy y DuckDNS. Migración de las 9 bases de datos con `init-databases.sql`. Compilación del primer APK release de Flutter apuntando a producción. | Backend 100% operativo bajo HTTPS/WSS público. APK disponible para el equipo. Pruebas cruzadas entre los integrantes con redes 4G/5G. | Validación de certificados Let's Encrypt automáticos, no repudio en audit-trail e inspección de logs sanitizados sin secretos. |
| **15 ene – Finales enero 2027 (fecha estimada)** (Congelamiento & Ensayo) | Congelamiento de código fuente. Carga masiva de datos demostrativos (instituciones, alumnos, padres, guardias). Verificación de telemetría Prometheus/Grafana y publicación final del APK en GitHub Releases. | Sistema listo para sustentación con múltiples usuarios concurrentes en el aula. Demostración fluida web y móvil validada. | Simulación de contingencia con Cloudflare Tunnel por si la red de la facultad presenta filtrado de puertos o firewalls restrictivos. |

## 6. Distribución de Roles y Responsabilidades del Equipo

Las cinco personas de **Desarrollo de Software Seguro** trabajan en el backend: diseño de datos, APIs y pruebas de sus servicios. Las dos personas de **Aplicaciones Web Avanzadas** trabajan en los clientes de sus repositorios: Chris en la SPA web y Esteban en la aplicación móvil. La asignación cubre los nueve microservicios con distribución **2 + 2 + 2 + 2 + 1**. Cada base de datos y servicio tiene un único responsable primario; las integraciones se coordinan mediante los contratos compartidos.

| Integrante | Materia | Repositorio | Responsabilidad |
| :--- | :--- | :--- | :--- |
| **Katiuska Lita** | **Desarrollo de Software Seguro** | [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | Backend y criptografía. Responsable de `ms-auth` (`db_auth`: Argon2id, TOTP, JWT RS256) y `ms-retiros` (`db_retiros`: pases QR, anti-replay, transacciones ACID y cifrado de evidencia). |
| **Evelin Rocha** | **Desarrollo de Software Seguro** | [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | Responsable de los dos servicios existentes que ya trabajó: `ms-auditoria` (`db_auditoria`, bitácora append-only y hash-chain) y `ms-notificaciones` (`db_notificaciones`, historial y push FCM). Su alcance **no incluye `ms-chat`**; ese servicio tiene responsable independiente. |
| **Eduardo Arcos** | **Desarrollo de Software Seguro** | [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | Responsable de `ms-instituciones` (`db_instituciones`, instituciones, cursos y puertas) y `ms-estudiantes` (`db_estudiantes`, padrón y relaciones padre-estudiante). Apoya pruebas de integración y seguridad. |
| **Claudio Peñaherrera** | **Desarrollo de Software Seguro** | [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | Responsable de `ms-identidades` (`db_identidades`, perfiles y membresías RBAC) y `ms-cuidadores` (`db_cuidadores`, autorizaciones y personas bloqueadas). |
| **Génesis Vásconez** | **Desarrollo de Software Seguro** | [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | Responsable de `ms-chat` (`db_chat`, Django Channels, WebSockets WSS, salas y presencia). El alcance incluye separar y portar a este servicio la funcionalidad de chat que actualmente está dentro de `ms-notificaciones`; no modifica el alcance de Eve en notificaciones. |
| **Christian Puchaicela** | **Aplicaciones Web Avanzadas** | [`retiro-admin-web`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web) | Responsable de las pantallas web administrativas para el Administrador del Sistema y el Administrador Escolar, en Vue.js 3, Vite, Pinia y Vue Router. Integra APIs mediante contratos publicados por backend. |
| **Esteban** | **Aplicaciones Web Avanzadas** | [`retiro-mobile-app`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app) | Responsable de los flujos móviles previstos para Padres, Guardias y Cuidadores Fijos en Flutter, incluido el escaneo de QR y el consumo de APIs/WSS definidos por backend. El issue padre móvil #1 y el roadmap contemplan ese alcance. |

### 6.1. Responsabilidades transversales y coordinación

* **Migración desde el monolito:** `src/apps/` se conserva temporalmente en `main` para consultar y adaptar reglas de negocio, modelos, validaciones y pruebas al microservicio asignado. `src/config/` y `src/shared/` permanecen como contexto de apoyo mientras se migra; no se deben importar ni desplegar como monolito. Las plantillas y recursos estáticos heredados no se conservan en este repositorio; la nueva SPA se implementa en `retiro-admin-web` con Vue. Retirar el código de referencia cuando los reemplazos de dominio y sus pruebas estén verificados.
* **Infraestructura backend:** se coordina entre las cinco personas de Desarrollo de Software Seguro; las decisiones de Compose, SQL Server, Redis, RabbitMQ, MinIO, Caddy y CI/CD se documentan y revisan como trabajo compartido en `retiro-backend-api`, no se asignan como sustituto del trabajo de servicios.
* **Bases de datos y APIs:** la persona responsable de cada microservicio define su esquema, migraciones, endpoints y pruebas; las referencias a otras bases son por ID y se validan mediante APIs/eventos.
* **Contratos:** cualquier cambio de JWT, eventos RabbitMQ o contratos OpenAPI se revisa con los servicios y clientes afectados antes de integrarlo.
* **Límite entre notificaciones y chat:** `ms-notificaciones` conserva la propiedad de `Notificacion`, `DispositivoFCM` y el despacho push. `ms-chat` es propietario de `SalaChat`, `SalaParticipante`, `MensajeChat`, `LecturaMensajeChat`, WebSockets de chat y presencia. La extracción del chat desde el código existente debe coordinarse entre Eve y Génesis.
* **Alcance de esta distribución:** asignar responsables no significa que los nueve microservicios ya estén creados. La implementación se hará en issues por servicio; este documento fija propiedad y coordinación.

## 7. Plan de trabajo en GitHub e integración de los tres repositorios

### 7.1. Estado observado en GitHub

Revisión de los repositorios públicos de `SW-SEGURO-APP-PRETIRO` en sus ramas `main`, issues, pull requests y workflows de Actions, el 11 de diciembre de 2026 (hora local):

| Repositorio | Estado observado | Trabajo abierto observado |
|---|---|---|
| [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | `main` contiene `ms-auditoria` y `ms-notificaciones`; conserva `src/apps/`, `src/config/` y `src/shared/` temporalmente como referencia de migración, pero no las pantallas heredadas (`src/templates/`, `src/static/`) ni el arranque del monolito en la raíz. El Compose levanta dependencias compartidas, no los microservicios; las rutas reales del Gateway y `sql-init/` siguen pendientes. | Cinco issues abiertos para servicios backend: [#5 ms-chat](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/5), [#6 ms-auth y ms-retiros](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/6), [#7 ms-auditoria y ms-notificaciones](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/7), [#8 ms-instituciones y ms-estudiantes](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/8) y [#9 ms-identidades y ms-cuidadores](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/9). |
| [`retiro-admin-web`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web) | `main` contiene README y planificación; todavía no hay código de la SPA ni workflow de Actions. | [#1 SPA administrativa Vue 3](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web/issues/1), abierto. |
| [`retiro-mobile-app`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app) | `main` contiene README y planificación; todavía no hay código Flutter ni workflow de Actions. El issue #1 y el roadmap incluyen Padres, Guardias y Cuidador Fijo. | [#1 aplicación móvil Flutter](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app/issues/1), abierto. |

En la revisión no aparecieron workflows de GitHub Actions ni pull requests abiertos en ninguno de los tres repositorios. Por tanto, las rutas de CI/CD descritas en otras secciones son objetivos, no automatizaciones ya operativas. No se pudo verificar el estado del GitHub Project por falta de permisos de lectura; su existencia/configuración queda sin confirmar. La tabla es una fotografía al 11 de diciembre y debe revisarse antes de convertirla en fechas o compromisos de entrega.

### 7.2. Cómo organizar el trabajo en GitHub

1. **Mantener tres repositorios separados.** El backend es propietario de los servicios, sus datos y los contratos de integración; la web y el móvil son clientes independientes. No se deben copiar carpetas de los clientes al backend ni fusionar los repositorios para lograr la integración.
2. **Usar un GitHub Project de la organización** como tablero único y vincular allí los issues de los tres repositorios. Mantener como mínimo los campos `Status`, `Priority`, `Repository`, `Owner` y `Milestone`; registrar bloqueos y dependencias con enlaces explícitos a issues. Los issues existentes sirven como épicas iniciales: desglosarlos en tareas pequeñas cuando se pueda revisar y probar cada entrega por separado.
3. **Escribir cada issue con alcance comprobable.** Incluir objetivo, responsable, criterios de aceptación, contratos/endpoints afectados, pruebas esperadas y dependencias. Los issues de backend #5–#9 y los issues #1 de web y móvil ya identifican responsables y límites; conservar esa división de propiedad al crear subtareas.
4. **Trabajar mediante ramas cortas y PRs hacia `main`.** Usar nombres como `feat/6-emision-pases` o `fix/25-refresh-token`, enlazar el issue del mismo repositorio con `Closes #N` o `Refs #N` si es necesario y enlazar manualmente los issues dependientes de otros repos. No hacer commits directos a `main`.
5. **Revisar el PR antes de fusionar.** La descripción debe explicar el cambio, enlazar el issue y reportar pruebas. Exigir revisión de otra persona o configurar bypass y checks automáticos cuando los workflows estén configurados; activar protección de `main` y reglas de checks requeridos después de que esos checks existan. Un cambio de contrato requiere revisión de los responsables de backend y de cada cliente afectado.
6. **Versionar entregas coordinadas.** Etiquetar releases por repositorio y anotar qué versiones de API/contratos consumen los clientes. Un release web o móvil no debe depender de endpoints que todavía no estén desplegados en backend.

### 7.3. Contratos y límites entre repositorios

`retiro-backend-api` será la fuente de verdad de los contratos compartidos. El contrato JWT existente en [`contracts/jwt.md`](../contracts/jwt.md) debe preceder a la integración de inicio de sesión; el OpenAPI publicado por cada servicio será la fuente para las llamadas REST. Ningún cliente debe inventar rutas, roles, claims, códigos de error o estructuras de respuesta. Antes de que los clientes implementen cada flujo:

* Publicar el esquema OpenAPI versionado de los endpoints que realmente existen y generar o validar los DTOs de web y móvil contra ese esquema. Mantener separados endpoints implementados, propuestos y obsoletos.
* Completar una especificación versionada de eventos RabbitMQ: nombre, versión, productor, consumidores, identificador único, payload, institución/actor cuando aplique, política de reintentos y tratamiento de duplicados. El helper actual [`shared/event_bus.py`](../shared/event_bus.py) publica y consume colas durables, pero por sí solo no define ese contrato ni garantiza una publicación recuperable después de una caída.
* Definir compatibilidad de versiones y cambios incompatibles antes de fusionar cambios de JWT, OpenAPI o eventos. Mantener el token de acceso y la llave privada exclusivamente en backend; los clientes usan la URL pública del Gateway y no acceden directamente a servicios, bases de datos, RabbitMQ o Redis.
* Centralizar las URLs por ambiente mediante configuración de desarrollo, pruebas y producción. Los valores incluidos en el bundle web o móvil son públicos; secretos y credenciales de despliegue se guardan en secretos del ambiente de GitHub Actions, nunca en el repositorio ni en la aplicación cliente.

### 7.4. Secuencia propuesta y puertas de integración

| Fase | Trabajo coordinado | Criterio para avanzar |
|---|---|---|
| **0. Acordar contratos** | Confirmar JWT, roles, tenant, IDs, errores y reglas de compatibilidad; publicar OpenAPI por servicio y esquemas de eventos. Resolver discrepancias documentadas del modelo antes de que los consumidores dependan de ellas. | Web y móvil pueden generar/validar sus clientes contra contratos revisados; existe responsable de cada contrato. |
| **1. Completar base operativa backend** | Completar los servicios asignados en issues #5–#9, configurar cada base lógica/credencial, y agregar los servicios al Compose junto con SQL Server, Redis, RabbitMQ, almacenamiento de objetos y Caddy. Mantener health checks y configuración de desarrollo sin secretos. | Arranque limpio del stack, migraciones reproducibles y pruebas unitarias de cada servicio. El Gateway es el único punto de entrada para clientes. |
| **2. Integrar dominios y eventos** | Validar primero autenticación e identidades; después institución/estudiantes/cuidadores; luego retiros y QR; conectar notificaciones, auditoría y chat mediante sus contratos. Probar reintentos, idempotencia, autorización y aislamiento entre instituciones. | Pruebas de integración reproducibles para flujos completos y fallos de dependencias; ninguna FK ni acceso directo a la base de otro servicio. |
| **3. Construir web y móvil en paralelo** | Web implementa los flujos administrativos; móvil, los flujos de padres y guardias. Se puede avanzar antes con mocks o servidor de contratos, pero no se deben dar endpoints simulados por integrados. | Build y pruebas del cliente pasan; llamadas reales consumen solo contratos publicados; errores, expiración de sesión y estados de carga se manejan. |
| **4. Ensayo de extremo a extremo** | Levantar la versión candidata de los tres repositorios, recorrer el flujo completo de autenticación, permisos, operación de retiro, auditoría y notificación; validar WSS si el flujo lo usa. | Pruebas automatizadas contra el Gateway y una corrida manual documentada en navegador y dispositivos; regresiones y fallos críticos resueltos. |
| **5. Release coordinado** | Desplegar backend compatible, luego web y configuración móvil; publicar la versión móvil y las instrucciones de instalación. Verificar health checks, HTTPS/WSS, logs sin datos sensibles y plan de reversión. | Las versiones desplegadas y sus contratos están anotados; una verificación real posterior al despliegue completa los flujos críticos. |

### 7.5. Cómo debe funcionar el sistema conjunto

Los repositorios se integran en ejecución, no en un único repositorio:

```text
retiro-admin-web ─┐
                  ├─ HTTPS/WSS ─> Caddy / API Gateway ─> APIs de los microservicios
retiro-mobile-app ┘                                  ├─> SQL Server (bases aisladas por servicio)
                                                     ├─> Redis / RabbitMQ / Object Storage
                                                     └─> consumidores de auditoría y notificaciones
```

En desarrollo, un entorno Compose del backend debe poder levantar el conjunto de dependencias y servicios; web y móvil apuntan a ese Gateway mediante configuración local. En producción, el Gateway publica solo las rutas necesarias y enruta internamente a los servicios. Las aplicaciones cliente se despliegan por separado y pueden liberar versiones propias siempre que el backend mantenga compatibilidad con los contratos declarados.

El primer flujo de integración recomendado es autenticación y obtención del perfil; después, lectura/gestión de datos administrativos en web; y finalmente el flujo móvil de autorización y retiro con QR. El evento de retiro confirmado debe persistirse de forma confiable y procesarse de manera idempotente por auditoría y notificaciones. La separación de chat de `ms-notificaciones` se considera completa únicamente cuando `ms-chat` sustituya sus rutas/WSS, los clientes apunten al nuevo contrato y las pruebas de integración pasen; hasta entonces se conserva el comportamiento existente.

### 7.6. CI y definición de terminado

Crear primero workflows de validación en cada repositorio, y luego habilitarlos como checks requeridos:

* **Backend:** pruebas del servicio afectado, validación de migraciones/configuración y build de imágenes; un job de integración debe levantar el stack necesario para probar Gateway y eventos.
* **Web:** instalación reproducible, lint/test y build de producción; las pruebas de contrato deben detectar rutas o DTOs incompatibles.
* **Móvil:** `flutter analyze`, pruebas y build de verificación; la publicación firmada debe ser un paso separado, protegido por ambiente y secretos de release.
* **Todos:** no registrar secretos, llaves privadas, tokens, credenciales ni datos reales; configurar secretos de despliegue por ambiente y revisar artefactos antes de publicarlos.

Una tarea o PR de integración se considera terminada solo cuando su contrato está actualizado, pasan sus pruebas propias y las de consumidor/productor afectadas, el stack puede levantar la ruta correspondiente y queda claro qué versión del otro repositorio necesita. No marcar el sistema como integrado solo porque los tres repositorios compilan por separado.