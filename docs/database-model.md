# Modelo de datos: monolito actual y objetivo de microservicios

Las 20 tablas de negocio de los 7 módulos del monolito (versión base del 1er Bimestre).

* **Línea continua:** clave foránea real (solo dentro del mismo módulo).
* **Línea punteada:** referencia por id entre módulos, sin clave foránea (regla MM-03).
* Todas las tablas de un colegio llevan `institucion_id` (aislamiento por colegio). Para no saturar el diagrama solo se dibuja la línea en las tablas principales.
* Los **cinco roles** (Administrador del Sistema, Administrador Escolar, Padre, Guardia y Cuidador Fijo) se guardan en `Usuario`, diferenciados por el campo `rol`.
* `Cuidador` guarda a la persona que retira; si es fijo, `usuario_id` apunta a su cuenta en `Usuario`.
* `institucion_id = 0` en `EventoAuditoria` indica un evento global (sin institución).
* El módulo `chat` persiste notificaciones y mensajes. Las salas generales por institución están implementadas con historial en base de datos y entrega en tiempo real mediante WebSockets.

| Módulo | Tablas |
| --- | --- |
| instituciones | Institucion, Curso, Puerta, TokenVerificacion |
| cuentas | Usuario, Estudiante, RelacionPadreEstudiante |
| autenticacion | TokenRecuperacion |
| cuidadores | Cuidador, AutorizacionCuidador, PersonaBloqueada |
| retiros | SesionSalida, PaseQR, PaseEstudiante, Retiro |
| chat | Notificacion, SalaChat, SalaParticipante, MensajeChat |
| auditoria | EventoAuditoria |

Esta primera distribución describe el monolito histórico. `TokenVerificacion` permanece en su esquema legado, pero no forma parte del modelo objetivo porque el flujo acordado no verifica el correo antes de la aprobación.

### Campos adicionales de chat

| Tabla | Campos |
| --- | --- |
| `SalaChat` | `institucion_id`, `tipo`, `nombre`, `creada_en` |
| `SalaParticipante` | `institucion_id`, `sala_id`, `usuario_id` |
| `MensajeChat` | `institucion_id`, `sala_id`, `autor_id`, `contenido`, `enviado_en` |

El chat visible usa salas generales por institución. Las salas privadas están modeladas, pero no se consideran un flujo de mensajería directa validado de extremo a extremo. Las notificaciones y mensajes se entregan en tiempo real mediante Django Channels y Redis.

---

## BD pulida para migrar a microservicios (2do Bimestre)

Esta versión define **21 tablas** distribuidas en nueve microservicios. Se elimina `TokenVerificacion`: el registro institucional y la cuenta del Administrador Escolar quedan pendientes; al aprobarlos el Administrador del Sistema, la cuenta se activa con las credenciales definidas en el formulario, sin verificación previa del correo. El cuidador temporal no tiene cuenta ni `PerfilPersona`; sus datos mínimos viven en `Cuidador`. Las imágenes se almacenan cifradas en Object Storage. La distribución de servicios se basa en dominios, no en un límite artificial de tablas por servicio.

### Reglas de integridad y normalización aplicadas

* **Separación de identidad:** Cada usuario con cuenta tiene un `PerfilPersona` con sus datos civiles. El cuidador fijo tiene cuenta y perfil; el cuidador temporal no tiene ni cuenta ni perfil y conserva en `Cuidador` nombres, apellidos, número de documento y la clave de su foto de documento cifrada.
* **Sin correo ni teléfono para temporales:** El correo de acceso solo vive en `Usuario` (`db_auth`); el cuidador temporal no tiene correo, teléfono ni cuenta.
* **Trazabilidad entre servicios:** `usuario_id`, `actor_id`, `destinatario_id` y `autor_id` identifican cuentas de `ms-auth`; `perfil_id`, `padre_perfil_id`, `solicitada_por_perfil_id` y `guardia_perfil_id` identifican perfiles de `ms-identidades`. Son referencias por ID, no claves foráneas entre bases de datos.
* **Imágenes y retención:** Todas las imágenes se cifran antes de almacenarse en Object Storage. La foto del documento del cuidador temporal se conserva mientras exista al menos una autorización pendiente o vigente asociada a esa persona. Se elimina cuando todas sus autorizaciones se rechazan, revocan o completan; revocar una no elimina la foto si otra sigue vigente. La foto del estudiante se elimina al inactivarlo. La evidencia de entrega solo la ven el padre vinculado y el Administrador Escolar; se conserva según el plazo configurado por institución, 90 días por defecto.
* **Reglas temporales:** Cada institución tiene zona horaria, predeterminada a `America/Guayaquil`. Se permite un retiro por estudiante y día local. El límite es de cinco autorizaciones aprobadas y vigentes por estudiante; solicitudes pendientes no cuentan.
* **Aprobación y revocación:** El padre solicita una autorización; el Administrador Escolar la aprueba o rechaza. El padre y el Administrador Escolar pueden revocar una autorización aprobada. `RECHAZADO` es una solicitud no aprobada; `REVOCADO` es un permiso aprobado que se canceló. Los permisos FIJOS duran hasta revocación; los TEMPORALES cubren una salida grupal.
* **Cuentas:** La postulación institucional registra las credenciales del Administrador Escolar, que se activan al aprobarse la institución sin verificación previa del correo. El padre proporciona el correo del cuidador fijo; el sistema crea su cuenta después de aprobar la autorización y le asigna una contraseña temporal de cambio obligatorio. El cuidador temporal no tiene cuenta.
* **Pases grupales:** Cada hijo lleva su `autorizacion_id`. Solo se agrupan hermanos del mismo padre con la misma hora de salida; horarios diferentes requieren QR distintos. El QR se consume al primer escaneo válido. Se registran filas `Retiro` individuales por cada hijo efectivamente entregado; una entrega parcial deja pendientes los demás hijos, que requieren un QR nuevo.
* **Expiración QR:** El estático TEMPORAL se emite al aprobar la autorización y vence a la hora de salida + 20 minutos. El dinámico FIJO rota cada 30 segundos y vence a los 20 minutos o al límite de salida, lo que ocurra primero. Revocar una autorización incluida en un QR grupal invalida ese QR completo; se puede emitir otro para los hermanos que sigan autorizados.

### Distribución de tablas por dominio / microservicio

| Dominio / Microservicio | Tablas | Cambios aplicados respecto al monolito |
| --- | --- | --- |
| **MS Autenticación (`ms-auth`)** | `Usuario`, `TokenRecuperacion` | `Usuario` conserva **únicamente** credenciales y controles de seguridad (`correo`, `password_hash`, `totp_secreto_cifrado`, `intentos_fallidos`, `bloqueado_hasta`). Se eliminan datos personales, `rol`, `institucion_id` y `puerta_id`. |
| **MS Instituciones (`ms-instituciones`)** | `Institucion`, `Curso`, `Puerta` | Catálogo raíz (*Tenant*); incluye zona horaria y plazo de retención de evidencias. No existe verificación de correo previa. |
| **MS Identidades (`ms-identidades`)** | `PerfilPersona`, `MembresiaInstitucion` | `PerfilPersona` solo corresponde a usuarios con cuenta; `MembresiaInstitucion` vincula cuenta, institución, rol y puerta cuando aplica. Incluye los roles escolares; Administrador del Sistema es global. |
| **MS Estudiantes (`ms-estudiantes`)** | `Estudiante`, `RelacionPadreEstudiante` | Padrón y vínculos padre-estudiante administrados por el colegio. No se almacenan documentos legales de respaldo en esta versión. `Estudiante` usa `foto_key`, eliminada al inactivarlo. |
| **MS Cuidadores (`ms-cuidadores`)** | `Cuidador`, `AutorizacionCuidador`, `PersonaBloqueada` | `Cuidador.perfil_id` solo aplica a FIJOS. TEMPORALES guardan nombres, apellidos, documento y `foto_documento_key` cifrada, sin cuenta, perfil, teléfono ni correo. |
| **MS Retiros y QR (`ms-retiros`)** | `SesionSalida`, `PaseQR`, `PaseEstudiante`, `Retiro` | `PaseEstudiante.autorizacion_id` mantiene autorización individual por hijo. Un QR grupal puede abarcar hermanos con la misma hora de salida; el primer escaneo válido lo consume y permite registrar retiros parciales, uno por hijo entregado. `Retiro` impone unicidad por pase/estudiante y por estudiante/día local; almacena `foto_entrega_key` cifrada y `fecha_hora`. |
| **MS Notificaciones (`ms-notificaciones`)** | `Notificacion` | Desacoplado de chat (1 tabla) para gestión de alertas push sanitizadas (FCM / `FDP_ETC.2`) e historial de lectura por `destinatario_id`. |
| **MS Chat (`ms-chat`)** | `SalaChat`, `SalaParticipante`, `MensajeChat` | Microservicio dedicado en tiempo real (3 tablas) sobre WebSockets seguros (WSS) y Redis Pub/Sub, desacoplado por `institucion_id` y `usuario_id`. |
| **MS Auditoría (`ms-auditoria`)** | `EventoAuditoria` | Bitácora inmutable de solo-adición (1 tabla) con encadenamiento SHA-256 (`hash_anterior` / `hash_propio`). |

```mermaid
erDiagram
    Institucion ||..o{ Curso : "institucion_id"
    Institucion ||..o{ Puerta : "institucion_id"
    Institucion ||..o{ MembresiaInstitucion : "institucion_id"
    Institucion ||..o{ Estudiante : "institucion_id"
    Curso ||..o{ Estudiante : "curso_id"
    Puerta ||..o{ MembresiaInstitucion : "puerta_id (guardia)"
    Puerta ||..o{ Retiro : "puerta_id"

    Usuario ||--o{ TokenRecuperacion : "usuario_id"
    Usuario ||..|| PerfilPersona : "usuario_id"
    Usuario ||..o{ MembresiaInstitucion : "usuario_id"

    PerfilPersona ||--o{ RelacionPadreEstudiante : "padre_perfil_id"
    Estudiante ||--o{ RelacionPadreEstudiante : "estudiante_id"

    PerfilPersona ||..o| Cuidador : "perfil_id (solo FIJO)"
    Cuidador ||--o{ AutorizacionCuidador : "cuidador_id"
    Estudiante ||..o{ AutorizacionCuidador : "estudiante_id"
    PerfilPersona ||..o{ AutorizacionCuidador : "solicitada_por_perfil_id"
    Estudiante ||..o{ PersonaBloqueada : "estudiante_id"

    Cuidador ||..o{ SesionSalida : "cuidador_id"
    Cuidador ||..o{ PaseQR : "cuidador_id"
    SesionSalida o|--o{ PaseQR : "sesion_id (solo DINAMICO)"
    PaseQR ||--o{ PaseEstudiante : "pase_id"
    Estudiante ||..o{ PaseEstudiante : "estudiante_id"
    AutorizacionCuidador ||..o{ PaseEstudiante : "autorizacion_id"
    PaseQR ||--o{ Retiro : "pase_id"
    Estudiante ||..o{ Retiro : "estudiante_id"
    PerfilPersona ||..o{ Retiro : "guardia_perfil_id"

    Usuario ||..o{ Notificacion : "destinatario_id"
    Usuario ||..o{ EventoAuditoria : "actor_id"

    Institucion ||..o{ SalaChat : "institucion_id"
    SalaChat ||--o{ SalaParticipante : "sala_id"
    SalaChat ||--o{ MensajeChat : "sala_id"
    Usuario ||..o{ SalaParticipante : "usuario_id"
    Usuario ||..o{ MensajeChat : "autor_id"

    Usuario {
        bigint id PK
        string correo UK
        string password_hash
        text totp_secreto_cifrado
        bool totp_activo
        bool contrasena_temporal
        datetime expira_temporal
        int intentos_fallidos
        datetime bloqueado_hasta
        string estado_cuenta
        datetime creado_en
    }
    TokenRecuperacion {
        bigint id PK
        bigint usuario_id FK
        string hash_token UK
        datetime creado_en
        datetime expira_en
        datetime usado_en
    }
    PerfilPersona {
        bigint id PK
        bigint usuario_id UK
        string cedula UK
        string nombres
        string apellidos
        string telefono
        datetime actualizado_en
    }
    MembresiaInstitucion {
        bigint id PK
        bigint usuario_id
        bigint institucion_id
        string rol
        bigint puerta_id
        string estado
        datetime asignada_en
    }
    Institucion {
        bigint id PK
        string nombre
        string ruc UK
        string direccion
        string telefono
        string correo UK
        string responsable
        string estado
        string motivo_estado
        string zona_horaria
        int retencion_foto_entrega_dias
        datetime creada_en
        bigint creada_por_id
        datetime resuelta_en
        bigint resuelta_por_id
    }
    Curso {
        bigint id PK
        bigint institucion_id FK
        string nombre
        time hora_salida
        bool activo
    }
    Puerta {
        bigint id PK
        bigint institucion_id FK
        string nombre
        bool activa
    }
    Estudiante {
        bigint id PK
        bigint institucion_id
        string cedula
        string nombres
        string apellidos
        date fecha_nacimiento
        bigint curso_id
        time hora_salida_especial
        string foto_key
        string estado
    }
    RelacionPadreEstudiante {
        bigint id PK
        bigint institucion_id
        bigint padre_perfil_id FK
        bigint estudiante_id FK
        bool vigente
    }
    Cuidador {
        bigint id PK
        bigint institucion_id
        string tipo
        bigint perfil_id "NULL para TEMPORAL; requerido para FIJO"
        string cedula
        string nombres
        string apellidos
        string foto_documento_key "solo TEMPORAL; cifrada"
        datetime creado_en
    }
    AutorizacionCuidador {
        bigint id PK
        bigint institucion_id
        bigint cuidador_id FK
        bigint estudiante_id
        bigint solicitada_por_perfil_id
        string estado
        datetime solicitada_en
        bigint acceso_emitido_por_id
        datetime acceso_emitido_en
        bigint revocada_por_id
        datetime revocada_en
        bigint rechazada_por_id
        datetime rechazada_en
        datetime consumida_en
        string motivo_rechazo
        string firma_hmac
    }
    PersonaBloqueada {
        bigint id PK
        bigint institucion_id
        bigint estudiante_id
        string cedula
        string motivo
        bool activa
        bigint registrada_por_id
        datetime registrada_en
    }
    SesionSalida {
        bigint id PK
        bigint institucion_id
        bigint cuidador_id
        datetime inicia_en
        datetime expira_en
        int rotacion_actual
        string estado
    }
    PaseQR {
        bigint id PK
        bigint institucion_id
        bigint cuidador_id
        string tipo
        bigint sesion_id FK "NULL para QR ESTATICO"
        string hash_token UK
        int numero_rotacion
        datetime creado_en
        datetime expira_en
        datetime usado_en
        string estado
    }
    PaseEstudiante {
        bigint id PK
        bigint institucion_id
        bigint pase_id FK
        bigint estudiante_id
        bigint autorizacion_id
        datetime retirado_en
    }
    Retiro {
        bigint id PK
        bigint institucion_id
        bigint pase_id FK
        bigint guardia_perfil_id
        bigint puerta_id
        bigint estudiante_id
        string foto_entrega_key
        datetime fecha_hora
        date fecha_local
    }
    Notificacion {
        bigint id PK
        bigint institucion_id
        bigint emisor_id
        bigint destinatario_id
        string tipo
        string titulo
        string mensaje
        string referencia
        bool leida
        datetime creada_en
        datetime leida_en
    }
    EventoAuditoria {
        bigint id PK
        bigint institucion_id
        bigint secuencia
        string categoria
        string tipo
        bigint actor_id
        string resultado
        text detalle
        datetime fecha
        string hash_anterior
        string hash_propio UK
    }
    SalaChat {
        bigint id PK
        bigint institucion_id
        string tipo
        string nombre
        datetime creada_en
    }
    SalaParticipante {
        bigint id PK
        bigint institucion_id
        bigint sala_id FK
        bigint usuario_id
    }
    MensajeChat {
        bigint id PK
        bigint institucion_id
        bigint sala_id FK
        bigint autor_id
        text contenido
        datetime enviado_en
    }
```