# Diagrama entidad-relación del sistema

Las 20 tablas de negocio de los 7 módulos del monolito (versión base del 1er Bimestre).

- **Línea continua:** clave foránea real (solo dentro del mismo módulo).
- **Línea punteada:** referencia por id entre módulos, sin clave foránea (regla MM-03).
- Todas las tablas de un colegio llevan `institucion_id` (aislamiento por colegio). Para no saturar el diagrama solo se dibuja la línea en las tablas principales.
- Los **cinco roles** (Administrador del Sistema, Administrador Escolar, Padre, Guardia y Cuidador Fijo) se guardan en `Usuario`, diferenciados por el campo `rol`.
- `Cuidador` guarda a la persona que retira; si es fijo, `usuario_id` apunta a su cuenta en `Usuario`.
- `institucion_id = 0` en `EventoAuditoria` indica un evento global (sin institución).
- El módulo `chat` persiste notificaciones y mensajes. Las salas generales por institución están implementadas con historial en base de datos y entrega en tiempo real mediante WebSockets.

| Módulo | Tablas |
|---|---|
| instituciones | Institucion, Curso, Puerta, TokenVerificacion |
| cuentas | Usuario, Estudiante, RelacionPadreEstudiante |
| autenticacion | TokenRecuperacion |
| cuidadores | Cuidador, AutorizacionCuidador, PersonaBloqueada |
| retiros | SesionSalida, PaseQR, PaseEstudiante, Retiro |
| chat | Notificacion, SalaChat, SalaParticipante, MensajeChat |
| auditoria | EventoAuditoria |

### Campos adicionales de chat

| Tabla | Campos |
|---|---|
| `SalaChat` | `institucion_id`, `tipo`, `nombre`, `creada_en` |
| `SalaParticipante` | `institucion_id`, `sala_id`, `usuario_id` |
| `MensajeChat` | `institucion_id`, `sala_id`, `autor_id`, `contenido`, `enviado_en` |

El chat visible usa salas generales por institución. Las salas privadas están modeladas, pero no se consideran un flujo de mensajería directa validado de extremo a extremo. Las notificaciones y mensajes se entregan en tiempo real mediante Django Channels y Redis.

---

## BD pulida para migrar a microservicios (2do Bimestre)

Esta versión refina el modelo de 20 a **22 tablas** (separando identidad, perfiles y membresías institucionales) para garantizar aislamiento estricto de credenciales, soporte multi-colegio, retiro grupal de hermanos con trazabilidad individual, almacenamiento de imágenes en Object Storage (S3/MinIO) y cero acoplamiento entre bases de datos al extraer microservicios.

### Distribución de tablas por dominio / microservicio

| Dominio / Microservicio | Tablas | Cambios aplicados respecto al monolito |
|---|---|---|
| **MS Autenticación (`auth`)** | `Usuario`, `TokenRecuperacion` | `Usuario` conserva **únicamente** credenciales y controles de seguridad (`correo`, `password_hash`, `totp_secreto_cifrado`, `intentos_fallidos`, `bloqueado_hasta`). Se eliminan datos personales, `rol`, `institucion_id` y `puerta_id`. |
| **MS Instituciones (`instituciones`)** | `Institucion`, `Curso`, `Puerta`, `TokenVerificacion` | Se mantiene como catálogo raíz (*Tenant*) referenciado por ID. |
| **MS Cuentas y Perfiles (`cuentas`)** | `PerfilPersona`, `MembresiaInstitucion`, `Estudiante`, `RelacionPadreEstudiante` | **Nuevas tablas:** `PerfilPersona` (datos personales únicos) y `MembresiaInstitucion` (vincula `usuario_id` + `institucion_id` + `rol` + `puerta_id` para guardias). `Estudiante` cambia `binary foto_cifrada` por `string foto_key`. |
| **MS Cuidadores (`cuidadores`)** | `Cuidador`, `AutorizacionCuidador`, `PersonaBloqueada` | `Cuidador` evita duplicar datos personales cuando `perfil_id` existe (cuidadores fijos) y reemplaza `foto_cifrada` por `foto_key`. `PersonaBloqueada` añade `motivo` y `activa`. |
| **MS Retiros y QR (`retiros`)** | `SesionSalida`, `PaseQR`, `PaseEstudiante`, `Retiro` | `PaseEstudiante` añade `autorizacion_id` para permitir revocación granular por hijo/padre en pases grupales de hermanos. `Retiro` añade restricción `UNIQUE(pase_id, estudiante_id)`, reemplaza `foto_entrega_cifrada` por `foto_entrega_key` y unifica la marca temporal en `fecha_hora`. |
| **MS Notificaciones y Chat (`notificaciones`)** | `Notificacion`, `SalaChat`, `SalaParticipante`, `MensajeChat` | Sin cambios estructurales; opera desacoplado por `destinatario_id` e `institucion_id`. |
| **MS Auditoría (`auditoria`)** | `EventoAuditoria` | Bitácora inmutable de solo-adición con encadenamiento SHA-256 (`hash_anterior` / `hash_propio`). |

```mermaid
erDiagram
    Institucion ||..o{ Curso : "institucion_id"
    Institucion ||..o{ Puerta : "institucion_id"
    Institucion ||..o{ TokenVerificacion : "institucion_id"
    Institucion ||..o{ MembresiaInstitucion : "institucion_id"
    Institucion ||..o{ Estudiante : "institucion_id"
    Curso ||..o{ Estudiante : "curso_id"
    Puerta ||..o{ MembresiaInstitucion : "puerta_id (guardia)"
    Puerta ||..o{ Retiro : "puerta_id"

    Usuario ||--o{ TokenRecuperacion : "usuario"
    Usuario ||..|| PerfilPersona : "usuario_id"
    Usuario ||..o{ MembresiaInstitucion : "usuario_id"

    PerfilPersona ||--o{ RelacionPadreEstudiante : "padre_perfil"
    Estudiante ||--o{ RelacionPadreEstudiante : "estudiante"

    PerfilPersona ||..o| Cuidador : "perfil_id (fijo)"
    Cuidador ||--o{ AutorizacionCuidador : "cuidador"
    Estudiante ||..o{ AutorizacionCuidador : "estudiante_id"
    PerfilPersona ||..o{ AutorizacionCuidador : "solicitada_por_perfil_id"
    Estudiante ||..o{ PersonaBloqueada : "estudiante_id"

    Cuidador ||..o{ SesionSalida : "cuidador_id"
    Cuidador ||..o{ PaseQR : "cuidador_id"
    SesionSalida ||--o{ PaseQR : "sesion"
    PaseQR ||--o{ PaseEstudiante : "pase"
    Estudiante ||..o{ PaseEstudiante : "estudiante_id"
    AutorizacionCuidador ||..o{ PaseEstudiante : "autorizacion_id"
    PaseQR ||--o{ Retiro : "pase"
    Estudiante ||..o{ Retiro : "estudiante_id"
    PerfilPersona ||..o{ Retiro : "guardia_perfil_id"

    Usuario ||..o{ Notificacion : "destinatario_id"
    Usuario ||..o{ EventoAuditoria : "actor_id"

    Institucion ||..o{ SalaChat : "institucion_id"
    SalaChat ||--o{ SalaParticipante : "sala"
    SalaChat ||--o{ MensajeChat : "sala"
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
        datetime creada_en
        bigint creada_por_id
        datetime aprobada_en
        bigint aprobada_por_id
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
    TokenVerificacion {
        bigint id PK
        bigint institucion_id FK
        string hash_token UK
        datetime expira_en
        datetime usado_en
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
        bigint perfil_id
        string cedula
        string nombres
        string apellidos
        string telefono
        string correo
        string foto_key
        string firma_hmac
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
        datetime revocada_en
        bigint rechazada_por_id
        datetime rechazada_en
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
        bigint sesion_id FK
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