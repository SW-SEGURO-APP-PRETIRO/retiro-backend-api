# Plan de API REST y WebSockets

## 1. Entidades actuales

| Módulo | Entidades |
|---|---|
| `instituciones` | `Institucion`, `Curso`, `Puerta`, `TokenVerificacion` |
| `cuentas` | `Usuario`, `Estudiante`, `RelacionPadreEstudiante` |
| `autenticacion` | `TokenRecuperacion` |
| `cuidadores` | `Cuidador`, `AutorizacionCuidador`, `PersonaBloqueada` |
| `retiros` | `SesionSalida`, `PaseQR`, `PaseEstudiante`, `Retiro` |
| `chat` | `Notificacion`, `SalaChat`, `SalaParticipante`, `MensajeChat` |
| `auditoria` | `EventoAuditoria` |

Aunque `chat` tiene tablas para salas y mensajes, el alcance actual debe utilizar únicamente `Notificacion`.

### Relaciones principales

- `Institucion` contiene cursos, puertas, usuarios y estudiantes mediante `institucion_id`.
- `Curso` pertenece a una institución y agrupa estudiantes.
- `Usuario` representa los roles:
  - `ADMIN_SISTEMA`
  - `ADMIN_ESCOLAR`
  - `PADRE`
  - `GUARDIA`
  - `CUIDADOR_FIJO`
- `RelacionPadreEstudiante` relaciona padres con estudiantes.
- `Cuidador` puede ser temporal o fijo.
- `AutorizacionCuidador` vincula cuidador y estudiante.
- `SesionSalida` pertenece a un cuidador.
- `PaseQR` pertenece a una sesión opcional.
- `PaseEstudiante` vincula un pase con uno o varios estudiantes.
- `Retiro` registra la entrega física.
- `Notificacion` se persiste y se entrega también mediante WebSocket.
- `EventoAuditoria` registra eventos técnicos, de seguridad y operativos.

Los modelos están definidos en `src/apps`.

## 2. Convenciones de API

Prefijo:

```text
/api/v1/
```

Respuestas exitosas:

```json
{
  "datos": {},
  "mensaje": "Operación realizada correctamente"
}
```

Errores:

```json
{
  "error": {
    "codigo": "VALIDACION",
    "mensaje": "Datos inválidos",
    "detalles": {}
  }
}
```

La institución debe obtenerse del usuario autenticado y no confiar en un `institucion_id` enviado por el cliente.

## 3. Endpoints REST

## Autenticación

### `POST /api/v1/autenticacion/ingresar/`

**Roles:** público.

Entrada:

```json
{
  "correo": "usuario@correo.com",
  "contrasena": "********",
  "codigo_totp": "123456"
}
```

Respuesta:

```json
{
  "usuario": {
    "id": 1,
    "correo": "usuario@correo.com",
    "rol": "ADMIN_ESCOLAR",
    "institucion_id": 10
  },
  "sesion": {
    "autenticado": true,
    "requiere_cambio_contrasena": false
  }
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/autenticacion/cerrar-sesion/`

**Roles:** cualquier usuario autenticado.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/autenticacion/solicitar-recuperacion/`

Entrada:

```json
{
  "correo": "usuario@correo.com"
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/autenticacion/confirmar-recuperacion/`

Entrada:

```json
{
  "token": "token-recibido",
  "nueva_contrasena": "********"
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/autenticacion/cambiar-contrasena-temporal/`

**Roles:** cualquier usuario con contraseña temporal.

Entrada:

```json
{
  "contrasena_actual": "********",
  "nueva_contrasena": "********",
  "codigo_totp": "123456"
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/autenticacion/2fa/configurar/`

**Roles:** usuarios autenticados.

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

### `POST /api/v1/autenticacion/2fa/confirmar/`

**Roles:** usuarios autenticados.

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

## Instituciones

### `POST /api/v1/instituciones/`

**Rol recomendado:** `ADMIN_ESCOLAR` durante el proceso de registro inicial.

Entrada:

```json
{
  "nombre": "Unidad Educativa ABC",
  "ruc": "0999999999001",
  "direccion": "Av. Principal",
  "telefono": "0999999999",
  "correo": "contacto@abc.edu.ec",
  "responsable": "Nombre responsable"
}
```

Respuesta:

```json
{
  "id": 10,
  "nombre": "Unidad Educativa ABC",
  "estado": "PENDIENTE_APROBACION"
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `GET /api/v1/instituciones/mi-institucion/`

**Roles:** `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `PATCH /api/v1/instituciones/mi-institucion/`

**Rol:** `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/instituciones/{id}/aprobar/`

**Rol recomendado:** `ADMIN_SISTEMA`.

Entrada:

```json
{
  "aprobada": true,
  "motivo": ""
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### Cursos

```text
GET    /api/v1/instituciones/cursos/
POST   /api/v1/instituciones/cursos/
PATCH  /api/v1/instituciones/cursos/{id}/
DELETE /api/v1/instituciones/cursos/{id}/
```

**Rol:** `ADMIN_ESCOLAR`.

Entrada para crear:

```json
{
  "nombre": "7mo A",
  "hora_salida": "14:00:00",
  "activo": true
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### Puertas

```text
GET    /api/v1/instituciones/puertas/
POST   /api/v1/instituciones/puertas/
PATCH  /api/v1/instituciones/puertas/{id}/
DELETE /api/v1/instituciones/puertas/{id}/
```

**Rol:** `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

## Cuentas

### `GET /api/v1/cuentas/usuarios/`

**Roles:** `ADMIN_ESCOLAR`, `ADMIN_SISTEMA` con filtros limitados.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/cuentas/usuarios/`

**Rol:** `ADMIN_ESCOLAR`.

Entrada:

```json
{
  "correo": "padre@correo.com",
  "cedula": "0999999999",
  "nombres": "Ana",
  "apellidos": "Pérez",
  "telefono": "0999999999",
  "rol": "PADRE"
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `PATCH /api/v1/cuentas/usuarios/{id}/`

**Rol:** `ADMIN_ESCOLAR`, únicamente dentro de su institución.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/cuentas/usuarios/{id}/bloquear/`

### `POST /api/v1/cuentas/usuarios/{id}/desbloquear/`

**Rol:** `ADMIN_SISTEMA`.

Prioridad: `[1ER BIMESTRE - WEB]`

### Estudiantes

```text
GET    /api/v1/cuentas/estudiantes/
POST   /api/v1/cuentas/estudiantes/
PATCH  /api/v1/cuentas/estudiantes/{id}/
DELETE /api/v1/cuentas/estudiantes/{id}/
```

**Rol de escritura:** `ADMIN_ESCOLAR`.

Entrada para crear:

```json
{
  "cedula": "0999999999",
  "nombres": "Juan",
  "apellidos": "Pérez",
  "fecha_nacimiento": "2015-05-10",
  "curso_id": 3,
  "hora_salida_especial": null
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### Relaciones padre-estudiante

```text
GET    /api/v1/cuentas/relaciones-padre-estudiante/
POST   /api/v1/cuentas/relaciones-padre-estudiante/
DELETE /api/v1/cuentas/relaciones-padre-estudiante/{id}/
```

**Roles:** `ADMIN_ESCOLAR`, `PADRE`.

Entrada para crear:

```json
{
  "padre_id": 5,
  "estudiante_id": 20
}
```

La creación debe estar limitada al `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

## Cuidadores

### `GET /api/v1/cuidadores/`

**Roles:** `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/cuidadores/`

**Roles:** `PADRE`, `ADMIN_ESCOLAR`.

Entrada:

```json
{
  "tipo": "TEMPORAL",
  "cedula": "0999999999",
  "nombres": "Carlos",
  "apellidos": "Gómez",
  "telefono": "0999999999",
  "correo": ""
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `PATCH /api/v1/cuidadores/{id}/`

**Rol:** `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/cuidadores/{id}/solicitar-autorizacion/`

**Rol:** `PADRE`.

Entrada:

```json
{
  "estudiante_id": 20
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `GET /api/v1/cuidadores/autorizaciones/`

**Roles:** `PADRE`, `ADMIN_ESCOLAR`, `CUIDADOR_FIJO`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/cuidadores/autorizaciones/{id}/aprobar/`

**Rol:** `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/cuidadores/autorizaciones/{id}/revocar/`

**Roles:** `ADMIN_ESCOLAR`, `PADRE`, según el estado de la autorización.

Prioridad: `[1ER BIMESTRE - WEB]`

### Personas bloqueadas

```text
GET  /api/v1/cuidadores/personas-bloqueadas/
POST /api/v1/cuidadores/personas-bloqueadas/
```

**Rol:** `PADRE`.

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

## Retiros y QR

### `POST /api/v1/retiros/sesiones/`

**Rol:** `CUIDADOR_FIJO`.

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

### `POST /api/v1/retiros/pases-qr/estaticos/`

**Roles:** `PADRE`, `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/retiros/pases-qr/dinamicos/`

**Rol:** `CUIDADOR_FIJO`.

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

### `GET /api/v1/retiros/pases-qr/{id}/`

**Roles:** propietario, `GUARDIA`, `ADMIN_ESCOLAR`.

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/retiros/pases-qr/validar/`

**Rol:** `GUARDIA`.

Entrada:

```json
{
  "token": "token-del-qr",
  "puerta_id": 2
}
```

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

### `POST /api/v1/retiros/`

**Rol:** `GUARDIA`.

Entrada:

```json
{
  "pase_id": 40,
  "estudiante_id": 20,
  "puerta_id": 2
}
```

Prioridad: `[2DO BIMESTRE - MÓVIL/SEGURIDAD]`

### Retiros de consulta

```text
GET /api/v1/retiros/
GET /api/v1/retiros/{id}/
```

**Roles:** `ADMIN_ESCOLAR`, `GUARDIA`, con filtros según institución y puerta.

Prioridad: `[1ER BIMESTRE - WEB]`

## Notificaciones

Aunque el grupo de rutas se llamará `notificaciones`, el modelo actual está en la aplicación `chat`, específicamente en `src/apps/chat/models.py`.

### `GET /api/v1/notificaciones/`

**Rol:** cualquier usuario autenticado.

Prioridad: `[1ER BIMESTRE - WEB]`

### `PATCH /api/v1/notificaciones/{id}/leida/`

**Rol:** únicamente el destinatario.

Entrada:

```json
{
  "leida": true
}
```

Prioridad: `[1ER BIMESTRE - WEB]`

### `POST /api/v1/notificaciones/marcar-todas-leidas/`

**Rol:** usuario autenticado.

Prioridad: `[1ER BIMESTRE - WEB]`

No se deben crear endpoints de chat interactivo durante el primer bimestre.

## Auditoría

### `GET /api/v1/auditoria/tecnica/`

**Rol:** `ADMIN_SISTEMA`.

Incluye:

- intentos fallidos;
- bloqueos;
- cambios de estado;
- anomalías;
- eventos de autenticación.

Prioridad: `[1ER BIMESTRE - WEB]`

### `GET /api/v1/auditoria/operativa/`

**Rol:** `ADMIN_ESCOLAR`.

Incluye:

- retiros;
- autorizaciones;
- emisión de pases;
- validaciones realizadas.

Prioridad: `[1ER BIMESTRE - WEB]`

### `GET /api/v1/auditoria/{id}/`

**Roles:** `ADMIN_SISTEMA` o `ADMIN_ESCOLAR`, según el tipo de evento.

Prioridad: `[1ER BIMESTRE - WEB]`

La tabla `EventoAuditoria` ya tiene protección de solo-adición en Python y mediante trigger de SQL Server.

## 4. Arquitectura WebSocket

Ruta:

```text
/ws/notificaciones/
```

El consumidor debe autenticar al usuario mediante la sesión Django. No se debe aceptar `usuario_id` enviado por el cliente.

### Eventos cliente → servidor

#### Handshake

```json
{
  "evento": "conectar"
}
```

Respuesta:

```json
{
  "evento": "conexion_establecida",
  "usuario_id": 5,
  "institucion_id": 10
}
```

#### Presencia

```json
{
  "evento": "presencia",
  "estado": "ACTIVO"
}
```

#### Marcar notificación como leída

```json
{
  "evento": "notificacion.leer",
  "notificacion_id": 123
}
```

Respuesta:

```json
{
  "evento": "notificacion.leida",
  "notificacion_id": 123,
  "leida_en": "2026-11-15T20:00:00Z"
}
```

#### Heartbeat

```json
{
  "evento": "ping"
}
```

Respuesta:

```json
{
  "evento": "pong"
}
```

### Eventos servidor → cliente

#### Nueva notificación

```json
{
  "evento": "notificacion.nueva",
  "notificacion": {
    "id": 123,
    "tipo": "CUIDADOR_SOLICITADO",
    "titulo": "Nueva solicitud",
    "mensaje": "Se solicitó autorización para un cuidador",
    "referencia": "45",
    "creada_en": "2026-11-15T20:00:00Z"
  }
}
```

#### Solicitud de cuidador fijo

Destinatario: `ADMIN_ESCOLAR`.

```json
{
  "evento": "cuidador.solicitud",
  "autorizacion_id": 45,
  "estudiante_id": 20,
  "cuidador_id": 8
}
```

#### Anomalía de seguridad

Destinatario: `ADMIN_SISTEMA`.

```json
{
  "evento": "seguridad.anomalia",
  "tipo": "MULTIPLES_INTENTOS_FALLIDOS",
  "usuario_id": 5,
  "detalle": "Cuenta bloqueada temporalmente"
}
```

#### Retiro confirmado

Destinatarios posibles:

- `ADMIN_ESCOLAR`;
- padre relacionado;
- cuidador relacionado.

```json
{
  "evento": "retiro.confirmado",
  "retiro_id": 90,
  "estudiante_id": 20,
  "fecha_hora": "2026-11-15T19:30:00Z"
}
```

### Redis y grupos Channels

Grupos recomendados:

```text
usuario_{usuario_id}
institucion_{institucion_id}
rol_ADMIN_SISTEMA
rol_ADMIN_ESCOLAR_{institucion_id}
```

La publicación debe hacerse desde servicios de dominio después de guardar la notificación en la base de datos. WebSocket no debe ser la única forma de entrega: la tabla `Notificacion` debe conservar el historial.

## 5. Inconsistencias y ajustes necesarios

### 5.1 Creación de la institución

El diseño actual mezcla dos responsabilidades:

- `Institucion.estado` tiene estados de aprobación.
- `Institucion.aprobada_por_id` sugiere que alguien aprueba la institución.
- El `Usuario` administrador del sistema no pertenece a una institución.
- Los demás usuarios sí deben tener `institucion_id`.

### Recomendación

La decisión de que el **Administrador Escolar gestione la institución** es conceptualmente correcta porque:

- administra la operación del colegio;
- gestiona estudiantes, cursos, puertas y usuarios;
- conoce la información institucional;
- respeta mejor la segregación de funciones.

Sin embargo, existe un problema de bootstrap: para crear el primer `ADMIN_ESCOLAR` debe existir algún usuario o proceso inicial.

La opción más segura es:

1. Una persona registra una institución y los datos del administrador escolar.
2. La institución queda `PENDIENTE_APROBACION`.
3. El `ADMIN_SISTEMA` solo valida, aprueba, suspende o rechaza la institución.
4. Una vez aprobada, el `ADMIN_ESCOLAR` administra su institución.

Así:

- `ADMIN_ESCOLAR` es responsable operativo.
- `ADMIN_SISTEMA` es responsable de la plataforma y control de seguridad.
- Se evita que el administrador del sistema opere estudiantes o retiros.

Para soportarlo correctamente sería conveniente agregar:

```text
Institucion.creada_por_id
Institucion.aprobada_por_id
```

También puede crearse la cuenta inicial dentro de una transacción de onboarding.

### 5.2 `Cuidador` no tiene estado de aprobación

Actualmente `Cuidador` tiene `tipo`, pero el flujo de autorización utiliza el estado de `AutorizacionCuidador`.

Esto puede funcionar, pero hay que distinguir:

- estado del cuidador;
- estado de la autorización cuidador-estudiante.

Recomendación:

- Mantener `AutorizacionCuidador.estado` para la aprobación por estudiante.
- Agregar un estado a `Cuidador` solo si se requiere aprobar globalmente a la persona.

### 5.3 Falta estado de presencia persistente

La presencia puede mantenerse temporalmente en Redis, pero no existe una tabla para historial de conexiones.

Para el primer bimestre no es imprescindible persistirla. Si se requiere auditoría, agregar posteriormente:

```text
PresenciaUsuario
```

o registrar eventos de conexión en `EventoAuditoria`.

### 5.4 Relaciones por ID sin claves foráneas

Varios campos son solamente enteros:

```text
usuario_id
estudiante_id
cuidador_id
guardia_id
puerta_id
```

Esto respeta la decisión modular documentada, pero permite referencias a registros inexistentes.

Debe existir validación en los servicios para comprobar:

- que el objeto exista;
- que pertenezca a la misma institución;
- que el rol sea válido;
- que la relación esté vigente.

### 5.5 Auditoría técnica y operativa

Existe una sola tabla: `auditoria_eventoauditoria`.

No es necesario crear dos tablas. Se puede separar mediante:

```text
tipo = SEGURIDAD
tipo = OPERATIVO
```

o agregando un campo:

```text
categoria = TECNICA | OPERATIVA
```

La segunda opción facilita consultas y permisos.

### 5.6 Chat

Las tablas `SalaChat`, `SalaParticipante` y `MensajeChat` existen, pero no deben exponerse todavía.

Para el primer bimestre solamente se utilizará:

```text
chat_notificacion
```

## 6. OpenAPI

Sí, se puede generar el contrato automáticamente.

La recomendación es utilizar:

```text
Django REST Framework
drf-spectacular
```

El flujo sería:

1. Crear serializers para cada entidad.
2. Crear ViewSets o vistas API.
3. Definir permisos por rol.
4. Agregar descripciones y ejemplos.
5. Generar el esquema OpenAPI.
6. Publicar documentación Swagger y ReDoc.

Rutas sugeridas:

```text
/api/schema/
/api/docs/
/api/redoc/
```

OpenAPI documentaría:

- métodos HTTP;
- rutas;
- payloads;
- respuestas;
- códigos de error;
- autenticación;
- roles;
- ejemplos.

Los WebSockets no se documentan completamente con OpenAPI. Para ellos conviene crear también un contrato AsyncAPI que documente:

- eventos;
- payloads;
- respuestas;
- grupos;
- autenticación;
- errores.

## 7. Orden recomendado de implementación

1. Autenticación y sesiones.
2. Permisos y aislamiento por institución.
3. Institución, cursos y puertas.
4. Usuarios y estudiantes.
5. Relaciones padre-estudiante.
6. Cuidadores y autorizaciones.
7. Notificaciones persistidas.
8. WebSocket de notificaciones.
9. Auditoría técnica y operativa.
10. Pases QR y retiros.
11. Flujos móviles, QR dinámico y controles avanzados de seguridad.

La fase inicial debe enfocarse en los paneles web de `ADMIN_SISTEMA` y `ADMIN_ESCOLAR`, dejando QR dinámico, guardia y aplicación móvil para el segundo bimestre.
