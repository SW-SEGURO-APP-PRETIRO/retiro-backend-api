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

El sistema evoluciona de un monolito modular a una arquitectura distribuida de **9 microservicios autónomos** y **26 tablas** en **9 bases de datos lógicas aisladas** (*Database-per-Service*):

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
   * **Cuidador Fijo:** El padre lo registra con nombres, apellidos, número de documento, foto del documento en PNG y correo. No lo aprueba. El Administrador Escolar aprueba o rechaza. Tras la aprobación, el sistema crea su cuenta en `ms-auth` y su perfil en `ms-identidades`, y envía una contraseña temporal al correo. El fijo genera sus propios pases QR dinámicos. No tiene rango de fechas: puede ir cualquier día de clase hasta que el padre o el Administrador Escolar lo revoque. Si dos padres registran la misma cédula con nombre o correo distintos, el colegio verifica a la persona y resuelve el conflicto antes de aprobar; al padre no se le informa. En toda primera aprobación el colegio verifica la identidad y el correo.
   * **Cuidador Temporal:** No posee cuenta, perfil, correo ni teléfono. El padre lo registra con los mismos datos civiles y la foto del documento en PNG, sin correo, elige un rango de 1 a 7 días y la autorización queda activa sin aprobación del colegio. La responsabilidad es del padre. El padre comparte un QR estático por el mecanismo de compartir del teléfono.
   * **Padre que retira:** No es un cuidador y no ocupa cupo. Con el vínculo vigente que creó el colegio puede emitir un QR dinámico para sí mismo. La cédula y la foto de su documento las entrega en el colegio y las carga el Administrador Escolar. La foto del documento del estudiante también la entrega el padre y la sube el colegio.
   * **Límite de autorizaciones:** Cada estudiante puede tener como máximo **5 autorizaciones delegadas aprobadas y vigentes** (fijos y temporales). El pase del propio padre no cuenta. Las solicitudes pendientes, rechazadas, revocadas o vencidas no ocupan cupo (`RS-26`). Revocar o llegar al fin del rango libera el cupo en ese momento.
   * Una autorización corresponde a un cuidador y un estudiante. `RECHAZADO` solo aplica al fijo y significa que la solicitud no fue aprobada. `REVOCADO` significa que una autorización activa fue cancelada. El temporal nace `APROBADA`.
4. **Generación de Pases QR dinámicos y estáticos (y pases grupales):**
   * El QR no contiene nombres ni documentos. Contiene un token opaco aleatorio. La cámara común muestra esa cadena y nada más. La fila `PaseQR` guarda solo el hash del token. La firma `HMAC-SHA256` protege la autorización en el servidor; no va impresa como ficha del niño. Un pase puede incluir hermanos del mismo padre con la misma hora de salida; si la hora difiere, se emiten pases separados.
   * **Salida normal (padre y cuidador fijo):** el QR dinámico se puede abrir ese día desde `hora_apertura_qr` (nace en **06:00**, configurable de 05:00 a 10:00) hasta la hora de salida más la holgura de la institución. Ese mismo instante es el vencimiento. La imagen rota cada 30 segundos. Abrirlo temprano no lo mata al cumplirse la duración de salida anticipada.
   * **Salida anticipada (padre y cuidador fijo):** acción distinta, solo antes de la hora de salida. Dura según `duracion_anticipada_minutos` (nace en **20 minutos**, configurable de 5 a 30) desde que se genera y también rota cada 30 segundos.
   * **Cuidador temporal:** el mismo QR estático vale cada día del rango, hasta la hora de salida más la holgura. No caduca al cabo de unos minutos de haberlo creado. El primer escaneo válido del día lo consume solo ese día; al día siguiente, dentro del rango, vuelve a servir.
   * **Parámetros de horario del QR por institución:** el Administrador Escolar puede ajustarlos en `mi-institucion/`, siempre con `step_up` y registro en auditoría: `holgura_minutos` (15 a 45, nace en **30**), `hora_apertura_qr` (05:00 a 10:00, nace en **06:00**), `duracion_anticipada_minutos` (5 a 30, nace en **20**) y `margen_previo_minutos` (0 a 30, nace en **15**, cuántos minutos antes de la salida se acepta el QR en la puerta). La hora de salida es la del curso, o la especial del estudiante si existe.
   * En una sola operación el guardia ve solo lo básico y registra un retiro por cada hijo entregado. Se permite entrega parcial: los hijos no entregados quedan pendientes y requieren un pase nuevo ese día. El código de ese día no se reactiva.
   * Si se revoca una autorización incluida en un QR grupal, se invalida el QR completo y se puede emitir otro con los hijos que sigan autorizados.
5. **Validación en puerta y evidencia fotográfica:** Los guardias escanean desde `retiro-mobile-app`, con sesión `GUARDIA`. `POST /api/v1/retiros/validar/` resuelve el token y, solo entonces, devuelve los datos. Otro rol recibe rechazo. El guardia ve nombres y número de documento de quien retira y del estudiante, y la foto del documento de los dos, también cuando quien retira es el padre. La ficha del titular no trae esa foto: la puerta la pide a ms-identidades. No ve teléfono, correo ni dirección. Esas fotos se descifran al vuelo y no se guardan en el teléfono. La captura de la entrega se cifra con **Fernet** (`foto_entrega_key`).
   * La jornada la define el Administrador Escolar al agregar al guardia: hora de inicio, hora de fin y días, en un solo tramo. El escaneo solo procede dentro de esa jornada, desde `margen_previo_minutos` antes de la salida (15 por defecto, 0 a 30) y dentro de la vigencia del pase. Un QR presentado antes de ese margen se rechaza, no se consume y no cuenta para las alertas de códigos inválidos. Fuera de jornada se niega aunque el QR siga vigente.
   * Un QR inválido se rechaza y no bloquea la cuenta del guardia ni el escaneo de otro QR válido. Un QR en la puerta equivocada no se consume. Tres inválidos en 10 minutos en la misma puerta avisan al Administrador Escolar; cinco, también al Administrador del Sistema.
   * La foto del documento del fijo y del temporal se conserva mientras exista al menos una autorización pendiente o vigente. Se elimina cuando todas quedan rechazadas, revocadas o completadas. Las imágenes siempre se cifran en Object Storage.
   * La foto del documento del estudiante se elimina al inactivarlo. La evidencia fotográfica de entrega se conserva según el plazo configurado por institución, con **90 días** por defecto. La evidencia del retiro solo puede verla el padre vinculado y el Administrador Escolar; el guardia la captura y el Administrador del Sistema no accede a ella.
   * Un estudiante solo puede tener un retiro registrado por día local, aunque se presenten pases distintos. Cada institución define su zona horaria, con `America/Guayaquil` como valor inicial.
6. **Confirmación de entrega, notificaciones push y chat en tiempo real:** Al confirmarse el retiro en `db_retiros`, se publica el evento `retiro.confirmado` en RabbitMQ. `ms-notificaciones` envía de inmediato una alerta push sanitizada vía **Firebase Cloud Messaging (FCM)** al padre, mientras `ms-chat` mantiene canales de comunicación institucional en tiempo real sobre `wss://`.
7. **Auditoría y trazabilidad inmutable:** Todo evento relevante (exitoso o fallido) se publica en RabbitMQ y es registrado por `ms-auditoria` en una bitácora *append-only* encadenada con hashes **SHA-256** (`hash_anterior` y `hash_propio`), visible únicamente en modo de solo lectura para la administración según su alcance.
8. **Postulación institucional:** El Administrador Escolar registra la institución y define sus credenciales en el formulario. La cuenta y la institución permanecen pendientes hasta la aprobación explícita del Administrador del Sistema; al aprobarse, se activa la cuenta con esas credenciales, sin verificación previa del correo. En cambio, al aprobarse un cuidador fijo, el sistema crea su cuenta y le asigna una contraseña temporal de cambio obligatorio; los temporales no tienen cuenta.

---

## 4. Requerimientos Funcionales de Seguridad (Mapeo a Common Criteria)

### 4.1. Protección de la Información (FCS)

* **FCS_CKM.1:** Los secretos criptográficos, llaves privadas RS256, claves HMAC y llaves maestras Fernet se almacenan fuera de las bases de datos y de los repositorios de código (variables de entorno seguras / gestores de secretos).
* **FCS_COP.1:** Contraseñas derivadas con **Argon2id**, con al menos 19 MiB de memoria, 2 iteraciones y paralelismo 1 (`m=19456`, `t=2`, `p=1`, mínimo de OWASP). Fotografías en reposo en MinIO/S3 cifradas con **Fernet** (AES-CBC + HMAC-SHA256); autorizaciones y pases QR firmados con **HMAC-SHA256**; tokens de sesión firmados con **JWT RS256**.
* **FCS_RBG.1:** Los códigos QR rotativos, tokens de recuperación y contraseñas temporales se generan con entropía criptográfica segura (`secrets`).

### 4.2. Identidad y Acceso (FIA)

* **FIA_AFL.1:** Bloqueo temporal automático de cuentas (15 minutos) tras **3 intentos fallidos consecutivos** de inicio de sesión (`RS-02`) y limitación de tasa (*rate limiting*) en el gateway Caddy.
* **FIA_ATD.1:** Separación estricta entre credenciales de acceso (`Usuario` en `db_auth`), identidad civil (`PerfilPersona` en `db_identidades`) y rol institucional (`MembresiaInstitucion`).
* **FIA_SOS.1:** Contraseña de 10 a 64 caracteres, sin obligar mayúscula, número ni símbolo; se rechazan claves comunes y las que contienen el correo o el nombre del colegio. Almacenamiento irreversible con Argon2id. La temporal la genera el sistema, caduca a las 72 horas y obliga a cambiarla y a enrolar TOTP en el primer ingreso. No hay caducidad periódica de la clave ya elegida.
* **FIA_UAU.2:** Todo acceso exige autenticación previa; la firma RS256 del JWT se verifica localmente en cada microservicio mediante `shared/jwt_auth.py`.
* **FIA_UAU.4:** Cada imagen del QR dinámico dura 30 segundos y no se reutiliza. El pase de salida normal sigue vigente hasta la hora de salida más la holgura, aunque se haya abierto temprano. El QR estático temporal se usa una vez por estudiante y por día, y al día siguiente vuelve a servir dentro del rango. El token de recuperación (`TokenRecuperacion`) es de un solo uso y dura 15 minutos.
* **FIA_UAU.5:** Segundo factor de autenticación (**2FA TOTP**, RFC 6238) obligatorio (`RS-03`). El secreto se muestra una sola vez al enrolar; después `totp_activo` queda en verdadero y el ingreso siguiente exige el código.
* **FIA_UAU.6:** Reautenticación con contraseña y TOTP (`step_up`) para operaciones sensibles. La marca dura 5 minutos desde la prueba y no se renueva al completar la acción. La pide el Administrador del Sistema al resolver una institución o una cuenta global; el Administrador Escolar al resolver cuidadores fijos, revocar, cambiar membresías, inactivar estudiantes, cambiar retención, holgura o parámetros de horario del QR (`hora_apertura_qr`, `duracion_anticipada_minutos`, `margen_previo_minutos`) y añadir otro administrador; el padre al solicitar un fijo, crear un temporal o revocar. Mostrar el QR del día, escanear y confirmar la entrega no la piden.
* **FIA_UAU.7:** Respuestas genéricas e idénticas ante fallos de autenticación para evitar enumeración de usuarios.
* **FIA_USB.1:** Vinculación estricta del sujeto autenticado mediante los *claims* verificados del JWT RS256 (`sub` como `usuario_id`, `perfil_id`, `institucion_id`, `rol`), ignorando identificadores arbitrarios enviados en el cuerpo de la petición.

### 4.3. Protección de Datos (FDP)

* **FDP_ACC.2 / FDP_ACF.1 / FDP_ETC.2:** Control de acceso estricto por institución y rol: el padre solo visualiza a sus hijos; el guardia solo visualiza la foto y nombre tras escanear un QR válido en su puerta y horario. Cumpliendo **FDP_ETC.2**, las notificaciones enviadas a plataformas externas (FCM) contienen únicamente descriptores generales sin nombres ni datos sensibles de menores.
* **FDP_ITC.1:** Toda imagen se rechaza si supera 5 MB (5.242.880 bytes), si está vacía, si no decodifica, si un lado mide menos de 200 px o si supera 20 megapíxeles. Manda la cabecera mágica, no la extensión. Se recodifica sin metadatos y después se cifra con Fernet. El padre y el estudiante aceptan PNG o JPEG, porque el archivo lo sube el colegio. El cuidador fijo o temporal solo acepta PNG (`.png`, `image/png`, cabecera `89 50 4E 47`), porque lo sube el padre desde la aplicación. La evidencia del guardia acepta PNG o JPEG con el mismo tope.
* **FDP_RIP.1:** Bloqueo de capturas de pantalla (`FLAG_SECURE`) y prohibición de almacenamiento persistente de fotografías o datos de menores en la caché del dispositivo del guardia.
* **FDP_ROL.1:** Operaciones críticas procesadas como transacciones atómicas ACID dentro de cada microservicio. `Retiro` admite una entrega por pase, estudiante y día local: el QR estático es la misma fila y cada día del rango deja la suya. Además impide más de un retiro por estudiante y día local (`institucion_id` + estudiante + fecha local).
* **FDP_SDC.1 / FDP_SDI.2:** Cifrado en reposo en Object Storage y validación de firma `HMAC-SHA256` en `AutorizacionCuidador` y `PaseQR`; si la firma no coincide, se deniega el retiro y se emite alerta de seguridad.
* **FDP_UCT.1:** Aislamiento de red interna en Docker Compose y cifrado en tránsito mediante TLS 1.3 (`https://` y `wss://`) terminado en Caddy v2.

### 4.4. Gestión de la Seguridad (FMT)

* **FMT_MSA.1:** Segregación de autoridades: el padre registra al cuidador fijo y el Administrador Escolar lo aprueba o rechaza. El temporal lo activa el padre, sin aprobación previa del colegio. El padre y el Administrador Escolar pueden revocar una autorización, siempre para un estudiante específico. El primer Administrador Escolar nace en la postulación; los siguientes los crea él desde el panel. El Administrador del Sistema aprueba instituciones y puede bloquear o sustituir cuentas globales.
* **FMT_MSA.2:** Validación estricta de esquemas y reglas de negocio mediante serializadores DRF (rechazo de fechas pasadas, puertas inactivas o personas en `PersonaBloqueada`).
* **FMT_MSA.3:** Principio de denegación por defecto: toda institución postulante y la cuenta de su Administrador Escolar permanecen pendientes hasta aprobación explícita del Administrador del Sistema. Al aprobarse, se activa la cuenta con las credenciales definidas en el formulario. La cuenta de un cuidador fijo se crea tras la aprobación de su autorización y recibe una contraseña temporal de cambio obligatorio; los cuidadores temporales no tienen cuenta.
* **FMT_MTD.1 / FMT_MTD.2:** Imposición en backend del límite de 5 autorizaciones aprobadas y vigentes por estudiante (`RS-26`); las solicitudes pendientes no ocupan cupo. Se restringe el acceso directo a bases de datos entre servicios.
* **FMT_REV.1:** La revocación afecta solo la autorización del estudiante seleccionado. Si estaba incluida en un QR grupal activo, se invalida ese QR completo y se emite uno nuevo solo para los hermanos que sigan autorizados. El Administrador del Sistema puede bloquear cuentas globales en `ms-auth` (revocando sus `jti` en Redis e invalidando sus pases); el Administrador Escolar puede desactivar membresías institucionales (`MembresiaInstitucion`) dentro de su propio plantel y revocar autorizaciones, lo que también invalida los pases activos asociados.
* **FMT_SAE.1:** El QR dinámico de salida normal se puede abrir desde `hora_apertura_qr` (06:00 por defecto, configurable de 05:00 a 10:00) hasta su vencimiento, que es la hora de salida más `holgura_minutos` (30 minutos por defecto, configurable de 15 a 45). El estático temporal vence en ese mismo instante de cada día de su rango. En la puerta el QR se acepta desde `margen_previo_minutos` antes de la salida (15 minutos por defecto, configurable de 0 a 30); uno presentado antes no se consume. El dinámico de salida anticipada vence según `duracion_anticipada_minutos` (20 minutos por defecto, configurable de 5 a 30). El dinámico rota cada 30 segundos. El estático de un temporal vale una vez por estudiante y por día dentro de su rango, y al día siguiente vuelve a servir hasta el fin del rango.
* **FMT_SMF.1 / FMT_SMR.1:** Definición cerrada de los cinco roles con cuenta (Administrador del Sistema, Administrador Escolar, Guardia, Padre, Cuidador Fijo) sin funciones ocultas.

### 4.5. Registro y Vigilancia (FAU)

* **FAU_ARP.1:** Emisión automática de alertas hacia la administración ante actividad sospechosa, intentos de alteración de firmas o inconsistencias de integridad.
* **FAU_GEN.1 / FAU_SAA.1:** Registro de eventos técnicos y operativos en `ms-auditoria` (logs sanitizados sin contraseñas ni tokens) y detección de anomalías (ej. múltiples escaneos QR inválidos consecutivos).
* **FAU_SAR.1:** Separación de vistas de bitácora (`RS-21`): el Administrador Escolar consulta eventos operativos de su institución, mientras que el Administrador del Sistema audita eventos técnicos y alertas globales de seguridad sin intervenir en la operación diaria del colegio.
* **FAU_STG.1 / FAU_STG.4:** Bitácora *append-only* en `db_auditoria` protegida con encadenamiento criptográfico `SHA-256` (`hash_anterior` / `hash_propio`) que impide modificar o borrar registros históricos sin invalidar la cadena.

---

## 5. Microservicios del Sistema (9 Servicios y 26 Tablas)

| Microservicio | Base de Datos | Tablas | Responsabilidad Principal |
| :--- | :--- | :--- | :--- |
| **`ms-auth`** | `db_auth` | `Usuario`, `TokenRecuperacion`, `AvisoPendiente` (3) | Autenticación Argon2id, 2FA TOTP, bloqueo por intentos fallidos, recuperación de clave y emisión de JWT RS256. `AvisoPendiente` guarda `cuenta.bloqueada` hasta que sale a RabbitMQ. |
| **`ms-instituciones`** | `db_instituciones` | `Institucion`, `Curso`, `Puerta` (3) | Gestión del catálogo multi-tenant de colegios, horarios de salida por curso y puertas físicas de evacuación. |
| **`ms-identidades`** | `db_identidades` | `PerfilPersona`, `MembresiaInstitucion`, `AvisoPendiente` (3) | Identidad civil única de usuarios con cuenta y asignación de roles institucionales RBAC. `AvisoPendiente` guarda los avisos de baja hasta que salen a RabbitMQ. |
| **`ms-estudiantes`** | `db_estudiantes` | `Estudiante`, `RelacionPadreEstudiante` (2) | Padrón estudiantil, fotografías en MinIO/S3 (`foto_key`) y vínculos legales de patria potestad/custodia. |
| **`ms-cuidadores`** | `db_cuidadores` | `Cuidador`, `AutorizacionCuidador`, `PropuestaFijo`, `PersonaBloqueada` (4) | Registro de cuidadores fijos y temporales (sin duplicar perfil ni correo), firmas HMAC-SHA256, límite de 5 autorizaciones vigentes por estudiante y listas de bloqueo. |
| **`ms-retiros`** | `db_retiros` | `SesionSalida`, `PaseQR`, `PaseEstudiante`, `Retiro` (4) | Emisión/validación de pases QR (30s en Redis), retiros grupales de hermanos, captura de evidencia cifrada con Fernet y registro atómico ACID. `EvidenciaHuerfana` y `AvisoPendiente` son colas operativas y no entran en esas cuatro. |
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
* **Estudiantes (`ms-estudiantes`):** Registrar, editar, activar o desactivar estudiantes; asociarlos a un curso; definir fecha de nacimiento, horario especial de salida y la foto del documento (`foto_key`) que el padre entregó en el colegio.
* **Padres y representantes (`ms-identidades` / `ms-auth`):** Crear y actualizar cuentas de representantes. La cédula y la foto del documento son obligatorias: el padre las entrega en el colegio y el administrador las carga. El sistema envía la clave temporal al correo.
* **Guardias (`ms-identidades` / `ms-instituciones`):** Al registrar un guardia, el administrador escolar asigna la puerta y la jornada en el mismo paso: hora de inicio, hora de fin y días. Fuera de ese tramo no puede escanear.
* **Asignaciones (`ms-estudiantes`):** Vincular estudiantes con sus padres o representantes legales y revisar o revocar vínculos incorrectos.
* **Cuidadores (`ms-cuidadores`):** Aprobar o rechazar solo solicitudes de cuidadores fijos, y revocar fijos o temporales. El temporal no entra a la bandeja de aprobación.
* **Cursos y horarios (`ms-instituciones`):** Crear y editar cursos, configurar la hora normal de salida y activar o desactivar cursos.
* **Puertas (`ms-instituciones`):** Registrar puertas de salida, activarlas o desactivarlas y relacionarlas con guardias.
* **Bitácora operativa (`ms-auditoria`):** Consultar eventos operativos de su institución (retiros, aprobaciones, asignaciones) en modo estrictamente de solo lectura.
* **Notificaciones y Chat (`ms-notificaciones` / `ms-chat`):** Consultar alertas y solicitudes recibidas, marcar notificaciones como leídas y comunicarse mediante las salas institucionales en tiempo real. (El Administrador del Sistema no accede a chats operativos escolares).
* **Mi institución (`ms-instituciones`):** Consultar y actualizar nombre, RUC, dirección, teléfono, responsable, zona horaria y días de retención (30 a 365, nace en 90). Los parámetros de horario del QR se ajustan con `step_up` y quedan en auditoría: `holgura_minutos` (15 a 45, nace en 30), `hora_apertura_qr` (05:00 a 10:00, nace en 06:00), `duracion_anticipada_minutos` (5 a 30, nace en 20) y `margen_previo_minutos` (0 a 30, nace en 15).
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