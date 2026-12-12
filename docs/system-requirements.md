# Requisitos del sistema de retiro escolar seguro

**Escuela Politécnica Nacional** | **Materias:** Aplicaciones Web Avanzadas & Desarrollo de Software Seguro | **GR5:** Eduardo Arcos, Katiuska Lita (Alison), Claudio Peñaherrera, Evelin Rocha, Génesis Vásconez, Chris, Esteban

---

## 1. Descripción del Proyecto

La propuesta busca desarrollar una plataforma escolar multi-institución enfocada en garantizar la seguridad durante el retiro de los estudiantes mediante la identificación estricta y trazable de los representantes autorizados. El sistema proporciona a los padres visibilidad completa sobre la persona que acude por sus hijos al finalizar la jornada académica, notificando cada entrega en tiempo real. Además, hace un fuerte énfasis en la protección rigurosa de los datos personales infantiles y evidencias fotográficas, limitando su acceso únicamente al personal autorizado de cada institución educativa.

### 1.1. Problema

Las instituciones educativas particulares pequeñas y medianas (PYMEs del sector educativo) necesitan controlar con rigor quién retira a los estudiantes al terminar la jornada. En esquemas tradicionales, el control depende de listas en papel y del reconocimiento visual del guardia, lo que expone a errores humanos, demoras y suplantaciones.

### 1.2. Propuesta

Una plataforma ofrecida como servicio multi-tenant a varias instituciones educativas que:

* Garantiza que únicamente las personas autorizadas por el padre (cuidadores fijos o temporales) retiren a los estudiantes.
* Da a los padres visibilidad completa sobre quién acude por sus hijos y notifica cada entrega mediante alertas push sanitizadas y chat institucional en tiempo real.
* Protege los datos personales y fotografías de los menores mediante cifrado en reposo (Fernet) y almacenamiento en Object Storage (MinIO/S3), limitando el acceso al personal autorizado de cada colegio. El proveedor del sistema no accede a datos operativos de los menores.
* Aísla por completo la información de cada institución (*multi-tenancy* lógico por `institucion_id`).

### 1.3. Modelo de Negocio

* **Proveedor (Equipo de Desarrollo):** Opera y supervisa la infraestructura de la plataforma con el rol de **Administrador del Sistema**.
* **Cliente (Cada Colegio):** Postula mediante el registro institucional, es aprobado por el proveedor y administra de forma autónoma su plantel mediante el rol de **Administrador Escolar**.

### 1.4. Objetivo General

Desarrollar un ecosistema web y móvil distribuido en microservicios que permita a instituciones educativas controlar de forma segura, auditable y trazable el retiro de estudiantes mediante la identificación estricta de las personas autorizadas.

---

## 2. Evolución de la Arquitectura del Sistema (2do Bimestre)

El sistema evoluciona de un monolito modular a una arquitectura distribuida de **9 microservicios autónomos** y **23 tablas** en **9 bases de datos lógicas aisladas** (*Database-per-Service*):

* **Aplicativo Móvil Nativo (`retiro-mobile-app` - Flutter / Dart):** Para Padres, Guardias y Cuidadores Fijos. Implementa bloqueo físico de capturas de pantalla (`FLAG_SECURE` / `flutter_windowmanager`), escaneo instantáneo de códigos QR (`mobile_scanner`), notificaciones push (FCM) y comunicación en tiempo real (`web_socket_channel` sobre `wss://`).
* **Aplicativo Web Administrativo (`retiro-admin-web` - Vue.js 3 + Vite + Pinia):** Single Page Application (SPA) desacoplada para el **Administrador del Sistema** y el **Administrador Escolar**, enfocada en gestión institucional, asignaciones, aprobación de cuidadores, chat y revisión de bitácoras inmutables.
* **Backend Distribuido (`retiro-backend-api` - Python 3.12 + Django + DRF):** Dividido en 9 microservicios independientes (`ms-auth`, `ms-instituciones`, `ms-identidades`, `ms-estudiantes`, `ms-cuidadores`, `ms-retiros`, `ms-notificaciones`, `ms-chat`, `ms-auditoria`), con contratos OpenAPI 3.0 generados mediante *drf-spectacular*.
* **Servidor WebSocket en Tiempo Real (`ms-chat` - Django Channels / Daphne + ASGI):** Microservicio dedicado para mensajería institucional full-duplex respaldado por **Redis 7** Pub/Sub.
* **Mensajería Asíncrona y Resiliencia:** **RabbitMQ 3** (AMQP) para desacoplar eventos críticos (`retiro.confirmado`, `pase.emitido`, auditoría y notificaciones) y **Circuit Breaker** (`pybreaker`) en las consultas síncronas desde `ms-retiros`.
* **Persistencia y Almacenamiento:** Instancia unificada de **Microsoft SQL Server 2022** con 9 bases de datos lógicas aisladas y usuarios confinados por servicio, **Redis 7** para control anti-replay de QR (TTL 30s) y **MinIO / AWS S3 / Cloudflare R2** para fotografías cifradas con Fernet (`foto_key`, `foto_entrega_key`).
* **Gateway Perimetral y Seguridad de Transporte:** **Caddy v2** como punto de entrada único `https://` y `wss://` con TLS 1.3, HSTS, cabeceras de seguridad y *rate limiting* contra DoS, orquestado con Docker Compose.

---

## 3. Requerimientos Funcionales y Reglas de Negocio

1. **Gestión y segregación de cuentas (RBAC):** El sistema soporta cinco roles operativos (**Administrador del Sistema**, **Administrador Escolar**, **Padre**, **Guardia** y **Cuidador Fijo**) más la figura de **Cuidador Temporal** (sin cuenta ni perfil de acceso), asegurando que cada usuario gestione únicamente la información permitida a su rol e institución (`MembresiaInstitucion`).
2. **Autenticación, 2FA y reautenticación:** Todos los usuarios con cuenta inician sesión mediante credenciales derivadas con **Argon2id** y un segundo factor obligatorio (**2FA TOTP**), recibiendo un **JWT firmado asimétricamente con RS256** validado de forma *stateless* en los microservicios. Acciones críticas (como autorizar o revocar cuidadores) exigen reautenticación temporal.
3. **Gestión de cuidadores fijos y temporales:**
   * **Cuidador Fijo:** El padre proporciona su correo para solicitar la autorización. Tras la aprobación, el sistema crea su cuenta en `ms-auth` y su perfil civil único en `ms-identidades` (`PerfilPersona`), y entrega una contraseña temporal de cambio obligatorio. Genera sus propios pases QR dinámicos desde la app móvil.
   * **Cuidador Temporal:** No posee cuenta (`Usuario`), perfil (`PerfilPersona`) ni correo electrónico. El padre registra en `Cuidador` sus nombres, apellidos, número de documento y una foto del documento; no se solicita teléfono. La imagen se cifra antes de almacenarse y se comparte el QR por un canal externo (WhatsApp).
   * **Límite de autorizaciones:** Cada estudiante puede tener como máximo **5 autorizaciones aprobadas y vigentes**. Las solicitudes pendientes, rechazadas, revocadas o vencidas no ocupan cupo (`RS-26`).
   * El Administrador Escolar decide si aprueba o rechaza cada solicitud. El padre inicia la solicitud y puede revocar su autorización; el Administrador Escolar también puede revocarla. Una autorización corresponde a un cuidador y un estudiante.
   * La autorización de un cuidador fijo permanece vigente hasta que el padre o el Administrador Escolar la revoque. La de un cuidador temporal cubre una sola salida grupal. `RECHAZADO` significa que la solicitud no fue aprobada; `REVOCADO` significa que una autorización aprobada fue cancelada.
4. **Generación de Pases QR dinámicos y estáticos (y pases grupales):**
   * Los códigos son de un solo uso y están firmados con `HMAC-SHA256`. Un pase puede incluir uno o varios hermanos del mismo padre; cada estudiante debe tener su propia autorización (`PaseEstudiante.autorizacion_id`). Solo se agrupan estudiantes con la misma hora de salida; si difiere, se emiten pases separados.
   * **Cuidador Temporal:** Al aprobarse la autorización, recibe un QR estático válido hasta la hora de salida más **20 minutos de holgura**. Es para una sola salida grupal.
   * **Cuidador Fijo:** Utiliza un QR dinámico desde la app móvil que **rota cada 30 segundos** (controlado en Redis con TTL anti-replay, `RS-29`) y vence a los **20 minutos**. También se invalida al llegar la hora de salida más 20 minutos; aplica el límite que ocurra primero.
   * El primer escaneo válido consume el QR inmediatamente. En una sola operación, el guardia ve al cuidador y los hijos incluidos, y registra un retiro individual por cada hijo efectivamente entregado. Se permite una entrega parcial: los hijos no entregados quedan pendientes y requieren un QR nuevo; el código consumido nunca se reactiva.
   * Si se revoca una de las autorizaciones incluidas en un QR grupal, se invalida inmediatamente el QR completo y se puede emitir otro con los hijos que sigan autorizados. La autorización del hermano no revocado permanece vigente.
5. **Validación en puerta y evidencia fotográfica:** Los guardias escanean el QR desde `retiro-mobile-app`. `ms-retiros` valida el token en Redis y verifica de forma resiliente (`pybreaker`) la autorización y ausencia de bloqueos (`PersonaBloqueada` en `ms-cuidadores`), vigencia del estudiante (`ms-estudiantes`) y puerta asignada (`ms-instituciones`). El guardia visualiza en memoria las fotografías descifradas al vuelo y captura la evidencia fotográfica de entrega, que se cifra con **Fernet** y se almacena en MinIO/S3 (`foto_entrega_key`).
   * La foto del documento del cuidador temporal se conserva mientras exista al menos una autorización pendiente o vigente asociada a esa persona. Se elimina cuando todas sus autorizaciones se rechazan, revocan o completan; revocar una autorización no elimina la foto si otra sigue vigente. Las imágenes siempre se cifran en Object Storage.
   * La foto de perfil del estudiante se elimina al inactivarlo. La evidencia fotográfica de entrega se conserva según el plazo configurado por institución, con **90 días** por defecto. La evidencia del retiro solo puede verla el padre vinculado y el Administrador Escolar; el guardia la captura y el Administrador del Sistema no accede a ella.
   * Un estudiante solo puede tener un retiro registrado por día local, aunque se presenten pases distintos. Cada institución define su zona horaria, con `America/Guayaquil` como valor inicial.
6. **Confirmación de entrega, notificaciones push y chat en tiempo real:** Al confirmarse el retiro en `db_retiros`, se publica el evento `retiro.confirmado` en RabbitMQ. `ms-notificaciones` envía de inmediato una alerta push sanitizada vía **Firebase Cloud Messaging (FCM)** al padre, mientras `ms-chat` mantiene canales de comunicación institucional en tiempo real sobre `wss://`.
7. **Auditoría y trazabilidad inmutable:** Todo evento relevante (exitoso o fallido) se publica en RabbitMQ y es registrado por `ms-auditoria` en una bitácora *append-only* encadenada con hashes **SHA-256** (`hash_anterior` y `hash_propio`), visible únicamente en modo de solo lectura para la administración según su alcance.
8. **Postulación institucional:** El Administrador Escolar registra la institución y define sus credenciales en el formulario. La cuenta y la institución permanecen pendientes hasta la aprobación explícita del Administrador del Sistema; al aprobarse, se activa la cuenta con esas credenciales, sin verificación previa del correo. En cambio, al aprobarse un cuidador fijo, el sistema crea su cuenta y le asigna una contraseña temporal de cambio obligatorio; los temporales no tienen cuenta.

---

## 4. Requerimientos Funcionales de Seguridad (Mapeo a Common Criteria)

### 4.1. Protección de la Información (FCS)

* **FCS_CKM.1:** Los secretos criptográficos, llaves privadas RS256, claves HMAC y llaves maestras Fernet se almacenan fuera de las bases de datos y de los repositorios de código (variables de entorno seguras / gestores de secretos).
* **FCS_COP.1:** Contraseñas derivadas con **Argon2id**; fotografías en reposo en MinIO/S3 cifradas con **Fernet** (AES-CBC + HMAC-SHA256); autorizaciones y pases QR firmados con **HMAC-SHA256**; tokens de sesión firmados con **JWT RS256**.
* **FCS_RBG.1:** Los códigos QR rotativos, tokens de recuperación y contraseñas temporales se generan con entropía criptográfica segura (`secrets`).

### 4.2. Identidad y Acceso (FIA)

* **FIA_AFL.1:** Bloqueo temporal automático de cuentas (15 minutos) tras **3 intentos fallidos consecutivos** de inicio de sesión (`RS-02`) y limitación de tasa (*rate limiting*) en el gateway Caddy.
* **FIA_ATD.1:** Separación estricta entre credenciales de acceso (`Usuario` en `db_auth`), identidad civil (`PerfilPersona` en `db_identidades`) y rol institucional (`MembresiaInstitucion`).
* **FIA_SOS.1:** Validación estricta de complejidad de contraseñas (mínimo 10 caracteres, entropía verificada y almacenamiento irreversible con Argon2id).
* **FIA_UAU.2:** Todo acceso exige autenticación previa; la firma RS256 del JWT se verifica localmente en cada microservicio mediante `shared/jwt_auth.py`.
* **FIA_UAU.4:** Los códigos QR (TTL 30s en Redis) y tokens de recuperación (`TokenRecuperacion`, 15 min) son de un solo uso para evitar repetición o reutilización.
* **FIA_UAU.5:** Segundo factor de autenticación (**2FA TOTP**, RFC 6238) obligatorio (`RS-03`).
* **FIA_UAU.6:** Reautenticación forzada (contraseña y código TOTP) para operaciones sensibles como autorizar o revocar cuidadores.
* **FIA_UAU.7:** Respuestas genéricas e idénticas ante fallos de autenticación para evitar enumeración de usuarios.
* **FIA_USB.1:** Vinculación estricta del sujeto autenticado mediante los *claims* verificados del JWT RS256 (`sub` como `usuario_id`, `perfil_id`, `institucion_id`, `rol`), ignorando identificadores arbitrarios enviados en el cuerpo de la petición.

### 4.3. Protección de Datos (FDP)

* **FDP_ACC.2 / FDP_ACF.1 / FDP_ETC.2:** Control de acceso estricto por institución y rol: el padre solo visualiza a sus hijos; el guardia solo visualiza la foto y nombre tras escanear un QR válido en su puerta y horario. Cumpliendo **FDP_ETC.2**, las notificaciones enviadas a plataformas externas (FCM) contienen únicamente descriptores generales sin nombres ni datos sensibles de menores.
* **FDP_ITC.1:** Validación, sanitización exhaustiva y reprocesamiento de imágenes cargadas al sistema (extensión, cabecera MIME y tamaño máximo de 5 MB) antes de cifrarlas y subirlas a MinIO/S3.
* **FDP_RIP.1:** Bloqueo de capturas de pantalla (`FLAG_SECURE`) y prohibición de almacenamiento persistente de fotografías o datos de menores en la caché del dispositivo del guardia.
* **FDP_ROL.1:** Operaciones críticas procesadas como transacciones atómicas ACID dentro de cada microservicio. `Retiro` conserva unicidad por estudiante y pase, además de impedir más de un retiro por estudiante y día local (`institucion_id` + estudiante + fecha local).
* **FDP_SDC.1 / FDP_SDI.2:** Cifrado en reposo en Object Storage y validación de firma `HMAC-SHA256` en `AutorizacionCuidador` y `PaseQR`; si la firma no coincide, se deniega el retiro y se emite alerta de seguridad.
* **FDP_UCT.1:** Aislamiento de red interna en Docker Compose y cifrado en tránsito mediante TLS 1.3 (`https://` y `wss://`) terminado en Caddy v2.

### 4.4. Gestión de la Seguridad (FMT)

* **FMT_MSA.1:** Segregación de autoridades: el padre solicita la autorización de un cuidador; el Administrador Escolar aprueba o rechaza la solicitud. El padre y el Administrador Escolar pueden revocar una autorización aprobada, siempre para un estudiante específico. El Administrador del Sistema aprueba instituciones y gestiona cuentas globales.
* **FMT_MSA.2:** Validación estricta de esquemas y reglas de negocio mediante serializadores DRF (rechazo de fechas pasadas, puertas inactivas o personas en `PersonaBloqueada`).
* **FMT_MSA.3:** Principio de denegación por defecto: toda institución postulante y la cuenta de su Administrador Escolar permanecen pendientes hasta aprobación explícita del Administrador del Sistema. Al aprobarse, se activa la cuenta con las credenciales definidas en el formulario. La cuenta de un cuidador fijo se crea tras la aprobación de su autorización y recibe una contraseña temporal de cambio obligatorio; los cuidadores temporales no tienen cuenta.
* **FMT_MTD.1 / FMT_MTD.2:** Imposición en backend del límite de 5 autorizaciones aprobadas y vigentes por estudiante (`RS-26`); las solicitudes pendientes no ocupan cupo. Se restringe el acceso directo a bases de datos entre servicios.
* **FMT_REV.1:** La revocación afecta solo la autorización del estudiante seleccionado. Si estaba incluida en un QR grupal activo, se invalida ese QR completo y se emite uno nuevo solo para los hermanos que sigan autorizados. El Administrador del Sistema puede bloquear cuentas globales en `ms-auth` (revocando sus `jti` en Redis e invalidando sus pases); el Administrador Escolar puede desactivar membresías institucionales (`MembresiaInstitucion`) dentro de su propio plantel y revocar autorizaciones, lo que también invalida los pases activos asociados.
* **FMT_SAE.1:** El QR estático temporal vence a la hora de salida programada más 20 minutos. El QR dinámico fijo vence a los 20 minutos o al llegar a ese límite de salida, lo que ocurra primero; rota cada 30 segundos. Todo QR se consume con el primer escaneo válido.
* **FMT_SMF.1 / FMT_SMR.1:** Definición cerrada de los cinco roles con cuenta (Administrador del Sistema, Administrador Escolar, Guardia, Padre, Cuidador Fijo) sin funciones ocultas.

### 4.5. Registro y Vigilancia (FAU)

* **FAU_ARP.1:** Emisión automática de alertas hacia la administración ante actividad sospechosa, intentos de alteración de firmas o inconsistencias de integridad.
* **FAU_GEN.1 / FAU_SAA.1:** Registro de eventos técnicos y operativos en `ms-auditoria` (logs sanitizados sin contraseñas ni tokens) y detección de anomalías (ej. múltiples escaneos QR inválidos consecutivos).
* **FAU_SAR.1:** Separación de vistas de bitácora (`RS-21`): el Administrador Escolar consulta eventos operativos de su institución, mientras que el Administrador del Sistema audita eventos técnicos y alertas globales de seguridad sin intervenir en la operación diaria del colegio.
* **FAU_STG.1 / FAU_STG.4:** Bitácora *append-only* en `db_auditoria` protegida con encadenamiento criptográfico `SHA-256` (`hash_anterior` / `hash_propio`) que impide modificar o borrar registros históricos sin invalidar la cadena.

---

## 5. Microservicios del Sistema (9 Servicios y 23 Tablas)

| Microservicio | Base de Datos | Tablas | Responsabilidad Principal |
| :--- | :--- | :--- | :--- |
| **`ms-auth`** | `db_auth` | `Usuario`, `TokenRecuperacion` (2) | Autenticación Argon2id, 2FA TOTP, bloqueo por intentos fallidos, recuperación de clave y emisión de JWT RS256. |
| **`ms-instituciones`** | `db_instituciones` | `Institucion`, `Curso`, `Puerta` (3) | Gestión del catálogo multi-tenant de colegios, horarios de salida por curso y puertas físicas de evacuación. |
| **`ms-identidades`** | `db_identidades` | `PerfilPersona`, `MembresiaInstitucion` (2) | Identidad civil única de usuarios con cuenta y asignación de roles institucionales RBAC. |
| **`ms-estudiantes`** | `db_estudiantes` | `Estudiante`, `RelacionPadreEstudiante` (2) | Padrón estudiantil, fotografías en MinIO/S3 (`foto_key`) y vínculos legales de patria potestad/custodia. |
| **`ms-cuidadores`** | `db_cuidadores` | `Cuidador`, `AutorizacionCuidador`, `PersonaBloqueada` (3) | Registro de cuidadores fijos y temporales (sin duplicar perfil ni correo), firmas HMAC-SHA256, límite de 5 autorizaciones vigentes por estudiante y listas de bloqueo. |
| **`ms-retiros`** | `db_retiros` | `SesionSalida`, `PaseQR`, `PaseEstudiante`, `Retiro` (4) | Emisión/validación de pases QR (30s en Redis), retiros grupales de hermanos, captura de evidencia cifrada con Fernet y registro atómico ACID. |
| **`ms-notificaciones`** | `db_notificaciones` | `Notificacion`, `DispositivoFCM` (2) | Consumidor RabbitMQ de eventos de dominio, historial de alertas, registro de tokens FCM y despacho Push sanitizado (`FDP_ETC.2`). |
| **`ms-chat`** | `db_chat` | `SalaChat`, `SalaParticipante`, `MensajeChat`, `LecturaMensajeChat` (4) | Mensajería institucional en tiempo real full-duplex sobre WebSockets (`WSS` / Django Channels / Redis Pub/Sub) y estado de lectura por participante. |
| **`ms-auditoria`** | `db_auditoria` | `EventoAuditoria` (1) | Consumidor RabbitMQ de eventos y persistencia en bitácora inmutable con hash-chain SHA-256. |

---

## 6. Estructura de Repositorios (2do Bimestre)

```text
github.com/SW-SEGURO-APP-PRETIRO/
├── retiro-backend-api/                [Microservicios Django + Caddy + SQL Server]
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── gateway/
│   │   └── Caddyfile                  [API Gateway perimetral HTTPS/WSS]
│   ├── shared/                        [Librería compartida: JWT RS256, RabbitMQ bus]
│   │   ├── jwt_auth.py
│   │   └── event_bus.py
│   ├── services/                      [9 Microservicios independientes]
│   │   ├── ms-auth/
│   │   ├── ms-instituciones/
│   │   ├── ms-identidades/
│   │   ├── ms-estudiantes/
│   │   ├── ms-cuidadores/
│   │   ├── ms-retiros/
│   │   ├── ms-notificaciones/
│   │   ├── ms-chat/
│   │   └── ms-auditoria/
│   ├── sql-init/
│   │   └── init-databases.sql         [9 bases de datos lógicas aisladas]
│   └── .github/workflows/ci.yml       [CI con pytest + bandit]
├── retiro-admin-web/                  [Frontend Administrativo - Vue.js 3]
│   ├── src/                           [Vue.js 3 + Vite + Pinia + Vue Router]
│   ├── Dockerfile
│   ├── .env.production
│   └── .github/workflows/deploy.yml
└── retiro-mobile-app/                 [Cliente Flutter propuesto; aún sin aplicación]
    ├── lib/                           [Dart: Padres, Guardias, Cuidadores Fijos]
    ├── pubspec.yaml
    ├── android/app/build.gradle
    └── .github/workflows/build-apk.yml
```

---

## 7. Funcionalidades por Rol Administrativo

### 7.1. Funcionalidades del Administrador Escolar (`retiro-admin-web`)

El panel escolar permite gestionar y supervisar la operación completa de su propia institución (con aislamiento estricto por `institucion_id`):

* **Resumen:** Ver el estado general del colegio, revisar solicitudes pendientes, alertas y novedades, e identificar estudiantes sin representante asignado.
* **Estudiantes (`ms-estudiantes`):** Registrar, editar, activar o desactivar estudiantes; asociarlos a un curso; definir fecha de nacimiento, fotografía (`foto_key`) y horario especial de salida.
* **Padres y representantes (`ms-identidades` / `ms-auth`):** Crear y actualizar cuentas de representantes; consultar sus datos de contacto y estado.
* **Guardias (`ms-identidades` / `ms-instituciones`):** Registrar guardias, asignarlos a una puerta específica y activar o desactivar sus cuentas.
* **Asignaciones (`ms-estudiantes`):** Vincular estudiantes con sus padres o representantes legales y revisar o revocar vínculos incorrectos.
* **Cuidadores (`ms-cuidadores`):** Revisar solicitudes de autorización (fijos y temporales), aprobar, rechazar o revocar accesos de cuidadores, y verificar quién solicitó el permiso y para qué estudiante.
* **Cursos y horarios (`ms-instituciones`):** Crear y editar cursos, configurar la hora normal de salida y activar o desactivar cursos.
* **Puertas (`ms-instituciones`):** Registrar puertas de salida, activarlas o desactivarlas y relacionarlas con guardias.
* **Bitácora operativa (`ms-auditoria`):** Consultar eventos operativos de su institución (retiros, aprobaciones, asignaciones) en modo estrictamente de solo lectura.
* **Notificaciones y Chat (`ms-notificaciones` / `ms-chat`):** Consultar alertas y solicitudes recibidas, marcar notificaciones como leídas y comunicarse mediante las salas institucionales en tiempo real. (El Administrador del Sistema no accede a chats operativos escolares).
* **Mi institución (`ms-instituciones`):** Consultar y actualizar nombre, RUC, dirección, teléfono y responsable del colegio.
* **Seguridad (`ms-auth`):** Iniciar y cerrar sesión con 2FA, cambiar contraseña temporal y recuperar la cuenta mediante token de un solo uso.

### 7.2. Funcionalidades del Administrador del Sistema (`retiro-admin-web`)

El Administrador del Sistema gobierna la plataforma global sin intervenir en la operación diaria de estudiantes o retiros de cada colegio:

1. **Gestionar instituciones (`ms-instituciones`):** Consultar todas las instituciones y sus estados (pendiente, activa, suspendida, rechazada), revisar datos registrados (nombre, RUC, dirección, teléfono, correo, responsable), suspender instituciones activas, reactivar suspendidas y auditar quién creó y aprobó cada plantel.
2. **Aprobar y rechazar registros (`ms-instituciones` / `ms-auth`):** Detectar postulaciones pendientes (`GET /api/v1/instituciones/pendientes/`), validar RUC y datos del administrador escolar, aprobar la institución activando directamente su cuenta (`POST /api/v1/instituciones/<id>/aprobar/`) o rechazar con motivo obligatorio.
3. **Supervisar cuentas globales (`ms-auth` / `ms-identidades`):** Consultar cuentas del sistema filtradas por rol, institución y estado; bloquear o desbloquear cuentas comprometidas sin modificar datos operativos escolares.
4. **Seguridad y control de acceso (`ms-auth`):** Iniciar/cerrar sesión con 2FA, cambiar contraseña temporal, supervisar bloqueos temporales, intentos fallidos y anomalías, y ejecutar reseteos seguros sin exponer contraseñas. *(Restricción explícita: no gestiona asignaciones padre-estudiante, estudiantes, cuidadores, cursos, puertas ni retiros operativos).*
5. **Bitácora técnica (`ms-auditoria`):** Consultar eventos técnicos y de seguridad (inicios de sesión exitosos/fallidos, bloqueos, recuperación de claves, códigos TOTP inválidos, cambios de estado institucional y errores críticos), visualizando fecha/hora UTC, tipo, resultado, actor, entidad, detalle sanitizado, secuencia, `hash_anterior`, `hash_propio` y estado de integridad de la cadena.
6. **Supervisión operativa global:** Visualizar métricas agregadas (cantidad de instituciones por estado, cuentas por rol, cuentas bloqueadas, alertas recientes y estado de salud `/health` de los 9 microservicios).
7. **Notificaciones del sistema (`ms-notificaciones`):** Recibir en tiempo real alertas de nuevas postulaciones institucionales, bloqueos de cuenta e incidentes de seguridad.
8. **Administrar administradores escolares:** Verificar que exista un administrador activo por institución, bloquear/desbloquear o sustituir administradores escolares de forma controlada y detectar cuentas pendientes de cambio de clave temporal.
9. **Validar configuración de integridad (`ms-auditoria`):** Supervisar la validez continua de la cadena de hashes SHA-256 y detectar inconsistencias sin posibilidad de alterar registros ni hashes en base de datos.
10. **Resumen de plataforma (Dashboard principal):** Panel ejecutivo con indicadores de instituciones por estado, cuentas bloqueadas, alertas de seguridad, últimos eventos técnicos y estado de contenedores/servicios.
11. **Mantenimiento seguro (etapa posterior):** Gestión parametrizada de políticas globales (umbrales de bloqueo, vigencia de contraseñas temporales, TTL de tokens de recuperación y mantenimiento controlado de servicios).

---

## 8. Asignación de Equipo

La distribución vigente de personas, servicios y repositorios está centralizada en [la arquitectura de microservicios](microservices-architecture.md#6-distribución-de-roles-y-responsabilidades-del-equipo). Los issues de cada repositorio detallan entregables y criterios de aceptación; este documento se enfoca en requisitos y reglas de negocio.