# Modelo de datos objetivo para microservicios

## Modelo aprobado: 26 tablas en nueve servicios

El modelo define **26 tablas** distribuidas en nueve microservicios. `EvidenciaHuerfana`, en `ms-retiros`, es la cola operativa de un objeto subido que no llegó a una fila de `Retiro`. `AvisoPendiente`, en el mismo servicio, es la cola de `pase.emitido` y `retiro.confirmado` que todavía no llegaron a RabbitMQ. El cuerpo es el evento: identificadores, la frase genérica de la bandeja y, en la copia de auditoría, categoría, resultado e IP. Ninguna de las dos entra en esas 26. El registro institucional y la cuenta del Administrador Escolar quedan pendientes; al aprobarlos el Administrador del Sistema, la cuenta se activa con las credenciales definidas en el formulario, sin verificación previa del correo. El cuidador temporal no tiene cuenta ni `PerfilPersona`; sus datos mínimos viven en `Cuidador`. Las imágenes se almacenan cifradas en Object Storage. La distribución de servicios se basa en dominios, no en un límite artificial de tablas por servicio.

### Reglas de integridad y normalización aplicadas

* **Separación de identidad:** Cada usuario con cuenta tiene un `PerfilPersona` con sus datos civiles. El padre, además, tiene `foto_documento_key`: la cédula y esa foto las entrega en el colegio y las carga el Administrador Escolar. El cuidador fijo tiene cuenta y perfil; el temporal no. Los dos guardan en `Cuidador` la foto del documento en PNG que sube el padre. La foto del documento del estudiante la sube el colegio en `Estudiante.foto_key`.
* **Sin correo ni teléfono para temporales:** El correo de acceso solo vive en `Usuario` (`db_auth`); el cuidador temporal no tiene correo, teléfono ni cuenta.
* **Trazabilidad entre servicios:** `usuario_id`, `actor_id`, `destinatario_id` y `autor_id` identifican cuentas de `ms-auth`; `perfil_id`, `padre_perfil_id`, `solicitada_por_perfil_id` y `guardia_perfil_id` identifican perfiles de `ms-identidades`. Son referencias por ID, no claves foráneas entre bases de datos.
* **Imágenes y retención:** Todas las imágenes se cifran antes de almacenarse en Object Storage. La foto del documento del fijo y del temporal se conserva mientras exista al menos una autorización pendiente o vigente de esa persona. Se elimina cuando todas quedan rechazadas, revocadas o completadas. La foto del estudiante se elimina al inactivarlo. La evidencia de entrega solo la ven el padre vinculado y el Administrador Escolar; se conserva según el plazo de la institución, entre 30 y 365 días, 90 por defecto.
* **Reglas temporales:** Cada institución tiene zona horaria, predeterminada a `America/Guayaquil`. Se permite un retiro por estudiante y día local. El límite es de cinco autorizaciones aprobadas y vigentes por estudiante; solicitudes pendientes no cuentan.
* **Aprobación y revocación:** El padre registra al fijo y el Administrador Escolar lo aprueba o rechaza. El temporal lo activa el padre, con `fecha_inicio` y `fecha_fin` de 1 a 7 días, y nace aprobado. El padre y el Administrador Escolar pueden revocar. `RECHAZADO` es una solicitud fija no aprobada; `REVOCADO` es un permiso cancelado. El fijo dura hasta revocación. El temporal dura el rango elegido y, dentro de él, una salida por estudiante y por día. El pase del propio padre (`es_titular`) no ocupa el cupo de 5.
* **Cuentas:** La postulación institucional registra las credenciales del Administrador Escolar, que se activan al aprobarse la institución sin verificación previa del correo. El padre proporciona el correo del cuidador fijo; el sistema crea su cuenta después de aprobar la autorización y le asigna una contraseña temporal de cambio obligatorio. Hasta entonces el correo se guarda cifrado en `PropuestaFijo` (`db_cuidadores`), y se borra al crear la cuenta; queda solo una huella HMAC. Si otro padre registra al mismo fijo con otro nombre o correo, su propuesta queda en `CONFLICTO` y el Administrador Escolar la resuelve antes de aprobarla. El cuidador temporal no tiene cuenta.
* **Pases grupales:** Cada hijo lleva su `autorizacion_id`. Solo se agrupan hermanos del mismo padre con la misma hora de salida; horarios diferentes requieren QR distintos. El QR se consume al primer escaneo válido. Se registran filas `Retiro` individuales por cada hijo efectivamente entregado; una entrega parcial deja pendientes los demás hijos, que requieren un QR nuevo.
* **Expiración QR:** El código impreso es un token opaco; `PaseQR.hash_token` guarda su hash. La salida normal se puede abrir desde `Institucion.hora_apertura_qr` (06:00 por defecto, 05:00 a 10:00) hasta su vencimiento: la hora de salida más `Institucion.holgura_minutos` (30 por defecto, 15 a 45). El estático temporal vence a esa misma hora cada día de su rango. En la puerta el QR se acepta desde `Institucion.margen_previo_minutos` (15 por defecto, 0 a 30) antes de la salida; presentarlo antes no lo consume. El dinámico de salida anticipada vence según `Institucion.duracion_anticipada_minutos` (20 por defecto, 5 a 30). El dinámico rota cada 30 segundos. El estático temporal se consume por día, no para siempre: `PaseQR.ultimo_dia_consumido` guarda el último día local en que se usó. `PaseQR.firma_hmac` cubre la fila, sus estudiantes y los límites de su sesión, incluida la modalidad, para detectar cambios hechos en la base. Revocar una autorización incluida en un QR grupal invalida ese QR completo.
* **Revocación de pases:** `PaseQR.emisor_id` y `PaseQR.acceso_emitido_en` dicen qué cuenta pidió el código y con qué ingreso. `ms-auth` al bloquear y `ms-identidades` al dar de baja escriben en Redis una marca de 30 minutos; la emisión y la puerta la leen antes de entregar o aceptar el código. `ms-auth` guarda además `cuenta.bloqueada` en su `AvisoPendiente` (solo la cola `retiros.revocaciones`) y lo reintenta hasta que RabbitMQ lo recibe. En el diagrama, `AvisoPendiente` es el de `db_identidades`: admite `auth.revocaciones` y `retiros.revocaciones`. El de `db_auth` es otra tabla, en otra base. `ms-retiros-worker` lee `retiros.revocaciones` y anula la fila: `cuenta.bloqueada` en todos los planteles, `membresia.desactivada` en uno, y `autorizacion.revocada` los que incluyen esa autorización. Los del cuidador temporal van con la cuenta del padre que los pidió. Un aviso no anula lo emitido con un ingreso posterior. La migración `0003` anula los pases anteriores a guardar el emisor.

### Distribución de tablas por dominio / microservicio

| Dominio / Microservicio | Tablas | Cambios aplicados respecto al monolito |
| --- | --- | --- |
| **MS Autenticación (`ms-auth`)** | `Usuario`, `TokenRecuperacion`, `AvisoPendiente` | `Usuario` conserva **únicamente** credenciales y controles de seguridad (`correo`, `password_hash`, `totp_secreto_cifrado`, `intentos_fallidos`, `bloqueado_hasta`). Se eliminan datos personales, `rol`, `institucion_id` y `puerta_id`. `AvisoPendiente` guarda `cuenta.bloqueada` hasta que RabbitMQ lo recibe; solo lleva ids. |
| **MS Instituciones (`ms-instituciones`)** | `Institucion`, `Curso`, `Puerta` | Catálogo raíz (*Tenant*); incluye zona horaria, plazo de retención y parámetros de horario del QR (`holgura_minutos`, `hora_apertura_qr`, `duracion_anticipada_minutos`, `margen_previo_minutos`). No existe verificación de correo previa. |
| **MS Identidades (`ms-identidades`)** | `PerfilPersona`, `MembresiaInstitucion`, `AvisoPendiente` | `PerfilPersona` solo corresponde a usuarios con cuenta. `MembresiaInstitucion` vincula cuenta, institución, rol, puerta del guardia y, para ese rol, el tramo de jornada. El Administrador del Sistema es global y no tiene membresía escolar. `AvisoPendiente` guarda, en la misma transacción que la baja, el aviso `membresia.desactivada` para `auth.revocaciones` y `retiros.revocaciones`, hasta que RabbitMQ lo recibe; solo lleva ids. |
| **MS Estudiantes (`ms-estudiantes`)** | `Estudiante`, `RelacionPadreEstudiante` | Padrón y vínculos padre-estudiante administrados por el colegio. `foto_key` es la foto del documento que el padre entrega y el colegio sube; se elimina al inactivar al estudiante. |
| **MS Cuidadores (`ms-cuidadores`)** | `Cuidador`, `AutorizacionCuidador`, `PropuestaFijo`, `PersonaBloqueada`, `AvisoPendiente` | `AvisoPendiente` guarda, en la misma transacción que la revocación, el aviso `autorizacion.revocada` para `retiros.revocaciones`, hasta que RabbitMQ lo recibe; solo lleva ids. Es otra tabla que la de `ms-identidades`, en `db_cuidadores`. `Cuidador.perfil_id` solo aplica a FIJOS. `PropuestaFijo` guarda los datos con que cada padre registró al fijo, para detectar suplantaciones; su correo va cifrado y solo dura hasta crear la cuenta. Fijo y temporal guardan `foto_documento_key` cifrada. El temporal no tiene cuenta, perfil, teléfono ni correo, y su autorización lleva `fecha_inicio` y `fecha_fin`. `es_titular` marca el pase del propio padre y queda fuera del cupo. |
| **MS Retiros y QR (`ms-retiros`)** | `SesionSalida`, `PaseQR`, `PaseEstudiante`, `Retiro` | `PaseEstudiante.autorizacion_id` mantiene autorización individual por hijo. Un QR grupal puede abarcar hermanos con la misma hora de salida; el primer escaneo válido lo consume y permite registrar retiros parciales, uno por hijo entregado. `Retiro` impone unicidad por pase/estudiante/día local y por estudiante/día local. El QR estático, que es una sola fila, puede dejar una entrega por día. La columna `foto_entrega_key` es la clave del objeto cifrado, no la imagen, y `fecha_hora` es el instante. `EvidenciaHuerfana` y `AvisoPendiente` son colas operativas y no entran en las 26 tablas. |
| **MS Notificaciones (`ms-notificaciones`)** | `Notificacion`, `DispositivoFCM` | Desacoplado de chat (2 tablas) para gestión de alertas push sanitizadas (FCM / `FDP_ETC.2`), registro de tokens de dispositivos móviles e historial de lectura por `destinatario_id`. |
| **MS Chat (`ms-chat`)** | `SalaChat`, `SalaParticipante`, `MensajeChat`, `LecturaMensajeChat` | Microservicio dedicado en tiempo real (4 tablas) sobre WebSockets seguros (WSS) y Redis Pub/Sub, con estado de lectura por participante y desacoplado por `institucion_id` y `usuario_id`. El `ADMIN_SISTEMA` no participa en chats escolares. |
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
    Cuidador ||--o{ PropuestaFijo : "cuidador_id (solo FIJO)"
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
    Usuario ||..o{ DispositivoFCM : "usuario_id"
    Usuario ||..o{ EventoAuditoria : "actor_id"

    Institucion ||..o{ SalaChat : "institucion_id"
    SalaChat ||--o{ SalaParticipante : "sala_id"
    SalaChat ||--o{ MensajeChat : "sala_id"
    MensajeChat ||--o{ LecturaMensajeChat : "mensaje_id"
    Usuario ||..o{ SalaParticipante : "usuario_id"
    Usuario ||..o{ MensajeChat : "autor_id"
    Usuario ||..o{ LecturaMensajeChat : "usuario_id"

    Usuario {
        bigint id PK
        string correo UK
        string password_hash
        text totp_secreto_cifrado
        bool totp_activo
        bigint totp_ultimo_paso
        bool contrasena_temporal
        datetime expira_temporal
        int intentos_fallidos
        datetime bloqueado_hasta
        int reautenticaciones_fallidas
        datetime reautenticacion_bloqueada_hasta
        string estado_cuenta
        string estado_previo "solo BLOQUEADA; estado al que vuelve"
        bigint institucion_postulada_id
        bool es_admin_sistema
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
        string foto_documento_key "obligatoria para PADRE; la sube el colegio; cifrada"
        datetime actualizado_en
    }
    MembresiaInstitucion {
        bigint id PK
        bigint usuario_id
        bigint institucion_id
        string rol
        bigint puerta_id
        time hora_inicio "solo GUARDIA"
        time hora_fin "solo GUARDIA"
        string dias_semana "solo GUARDIA"
        string estado
        datetime asignada_en
    }
    AvisoPendiente {
        bigint id PK
        string cola "auth.revocaciones | retiros.revocaciones"
        text cuerpo "evento JSON, solo ids"
        int intentos
        datetime creado_en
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
        int holgura_minutos
        time hora_apertura_qr
        int duracion_anticipada_minutos
        int margen_previo_minutos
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
        string foto_key "documento del estudiante; lo sube el colegio; cifrada"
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
        bool es_titular "true solo el pase del propio padre"
        string cedula
        string nombres
        string apellidos
        string foto_documento_key "FIJO y TEMPORAL, PNG, la sube el padre. Vacía si es_titular"
        datetime creado_en
    }
    PropuestaFijo {
        bigint id PK
        bigint cuidador_id FK
        bigint solicitada_por_perfil_id
        string nombres
        string apellidos
        string correo_cifrado "Fernet; se borra al crear la cuenta o descartarla"
        string correo_huella "HMAC-SHA256; compara sin guardar el correo"
        string foto_documento_key "solo en CONFLICTO; cifrada"
        string estado "VALIDA, CONFLICTO o DESCARTADA"
        datetime registrada_en
        bigint resuelta_por_id
        datetime resuelta_en
    }
    AutorizacionCuidador {
        bigint id PK
        bigint institucion_id
        bigint cuidador_id FK
        bigint estudiante_id
        bigint solicitada_por_perfil_id
        string estado
        datetime solicitada_en
        date fecha_inicio "solo TEMPORAL"
        date fecha_fin "solo TEMPORAL"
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
    AvisoPendienteCuidadores {
        bigint id PK
        string cola "retiros.revocaciones"
        text cuerpo "evento JSON, solo ids"
        int intentos
        datetime creado_en
    }
    SesionSalida {
        bigint id PK
        bigint institucion_id
        bigint cuidador_id
        datetime inicia_en
        datetime expira_en
        int rotacion_actual
        string estado
        string modalidad "NORMAL o ANTICIPADA"
    }
    PaseQR {
        bigint id PK
        bigint institucion_id
        bigint cuidador_id
        string tipo
        bigint sesion_id FK "NULL para QR ESTATICO"
        string hash_token UK
        int numero_rotacion
        bigint emisor_id "usuario_id del JWT; en el ESTATICO, el padre"
        datetime acceso_emitido_en "cuándo se emitió ese access"
        datetime creado_en
        datetime expira_en
        datetime usado_en
        date ultimo_dia_consumido "solo ESTATICO; día local del plantel"
        string estado
        string firma_hmac "HMAC-SHA256 con llave propia de ms-retiros"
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
    DispositivoFCM {
        bigint id PK
        bigint usuario_id
        string token UK
        datetime actualizado_en
    }
    EventoAuditoria {
        bigint id PK
        bigint institucion_id
        bigint secuencia
        string categoria
        string tipo
        bigint actor_id
        string ip_origen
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
        string pareja "UK con institucion_id y tipo"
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
    LecturaMensajeChat {
        bigint id PK
        bigint mensaje_id FK
        bigint usuario_id
        datetime leido_en
    }
```