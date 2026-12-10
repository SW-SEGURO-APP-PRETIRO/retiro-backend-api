# Pruebas del bloque A: autenticación, sesiones y permisos

## 1. Alcance

Esta guía prueba los endpoints actualmente implementados bajo:

```text
/api/v1/autenticacion/
```

Incluye:

- casos exitosos;
- credenciales inválidas;
- bloqueo después de tres intentos;
- sesiones Django;
- cambio de contraseña temporal;
- recuperación de contraseña;
- códigos HTTP;
- revisión de datos en SQL Server;
- diferencias entre Swagger y Postman;
- criterios para decidir el siguiente paso.

## 2. Estado inicial verificado

Antes de estas pruebas la base estaba vacía:

```text
usuarios: 0
instituciones: 0
tokens_recuperacion: 0
eventos_auditoria: 0
```

No se insertaron datos de prueba automáticamente. Las migraciones sí están aplicadas.

## 3. ¿Swagger o Postman?

Se pueden usar ambos.

### Swagger

Abrir:

```text
https://localhost:8443/api/docs/
```

Ventajas:

- muestra el contrato OpenAPI;
- permite ver payloads y respuestas;
- sirve para pruebas rápidas;
- está en el mismo origen y facilita las cookies de sesión.

Limitación:

- para probar varias cuentas, sesiones y casos de bloqueo resulta menos cómodo;
- se debe conservar la cookie de sesión;
- las peticiones `POST` autenticadas requieren CSRF.

### Postman

Es mejor para:

- colecciones de casos repetibles;
- conservar cookies;
- probar varias cuentas;
- comparar respuestas;
- automatizar pruebas posteriores.

Recomendación: usar Swagger para conocer el contrato y Postman para ejecutar la matriz completa de pruebas.

## 4. Preparar los servicios

Desde la raíz del proyecto:

```powershell
docker compose up -d --build app
docker compose ps
```

Esperar que `db` aparezca como `healthy` y `app` como `Up`.

Validar Django:

```powershell
docker compose exec app python manage.py check
docker compose exec app python manage.py showmigrations
```

Resultado esperado:

```text
System check identified no issues
```

Todas las migraciones deben aparecer con `[X]`.

## 5. Crear datos controlados de prueba

La aplicación todavía no tiene un endpoint de registro de usuarios. Para probar autenticación se deben crear datos mediante el shell de Django.

Abrir el shell:

```powershell
docker compose exec app python manage.py shell
```

Ejecutar lo siguiente dentro del shell:

```python
from datetime import timedelta
from django.utils import timezone
from apps.cuentas.models import Usuario, Rol
from apps.instituciones.models import Institucion

institucion = Institucion.objects.create(
    nombre="Institución de Prueba",
    ruc="0999999999001",
    direccion="Dirección de prueba",
    telefono="0999999999",
    correo="institucion-prueba@example.com",
    responsable="Responsable de Prueba",
    estado=Institucion.Estado.ACTIVA,
)

admin_sistema = Usuario.objects.crear_usuario(
    correo="admin.sistema@example.com",
    password="AdminSistema1!",
    cedula="1710000009",
    nombres="Admin",
    apellidos="Sistema",
    rol=Rol.ADMIN_SISTEMA,
    estado=Usuario.Estado.ACTIVA,
)

admin_escolar = Usuario.objects.crear_usuario(
    correo="admin.escolar@example.com",
    password="AdminEscolar1!",
    cedula="1710000017",
    nombres="Admin",
    apellidos="Escolar",
    rol=Rol.ADMIN_ESCOLAR,
    institucion_id=institucion.id,
    estado=Usuario.Estado.ACTIVA,
)

usuario_temporal = Usuario.objects.crear_usuario(
    correo="temporal@example.com",
    password="Temporal1!",
    cedula="1710000025",
    nombres="Usuario",
    apellidos="Temporal",
    rol=Rol.CUIDADOR_FIJO,
    institucion_id=institucion.id,
    estado=Usuario.Estado.ACTIVA,
)
usuario_temporal.contrasena_temporal = True
usuario_temporal.expira_temporal = timezone.now() + timedelta(hours=48)
usuario_temporal.save(update_fields=["contrasena_temporal", "expira_temporal"])
```

> Si la cédula escogida es rechazada por el validador ecuatoriano, usar una cédula válida distinta, pero usar valores distintos dentro de la misma institución.

Salir:

```python
exit()
```

Comprobar que fueron creados:

```powershell
docker compose exec app python manage.py shell -c "from apps.cuentas.models import Usuario; from apps.instituciones.models import Institucion; print(Usuario._base_manager.count(), Institucion.objects.count())"
```

## 6. Configuración de Postman

Crear una colección con esta variable:

```text
base_url = https://localhost:8443
```

En Postman, desactivar temporalmente la validación de certificados SSL para `localhost`, o importar el certificado local correspondiente.

Para conservar sesiones:

1. Ejecutar `POST /api/v1/autenticacion/ingresar/`.
2. Revisar que Postman guarde la cookie `sessionid`.
3. Para operaciones `POST` autenticadas, obtener primero una cookie CSRF mediante una página del mismo origen si existe.
4. Enviar:

```text
X-CSRFToken: <valor-de-la-cookie-csrftoken>
Referer: https://localhost:8443/
```

Swagger normalmente simplifica este manejo porque se ejecuta en el mismo origen.

## 7. Casos de prueba de autenticación

### 7.1 Inicio exitoso - Administrador del Sistema

```http
POST {{base_url}}/api/v1/autenticacion/ingresar/
Content-Type: application/json
```

```json
{
  "correo": "admin.sistema@example.com",
  "contrasena": "AdminSistema1!"
}
```

Esperado:

- HTTP `200`.
- Se crea una sesión Django.
- `datos.usuario.rol` es `ADMIN_SISTEMA`.
- `datos.usuario.institucion_id` es `null`.
- `datos.sesion.autenticado` es `true`.
- `datos.sesion.requiere_cambio_contrasena` es `false`.

Revisar en la base:

```sql
SELECT TOP 10
    id, correo, rol, estado, intentos_fallidos, bloqueado_hasta,
    contrasena_temporal, last_login
FROM dbo.cuentas_usuario
WHERE correo = 'admin.sistema@example.com';

SELECT TOP 10
    id, institucion_id, categoria, tipo, resultado, actor_id, fecha, detalle
FROM dbo.auditoria_eventoauditoria
WHERE tipo = 'INGRESO_EXITOSO'
ORDER BY id DESC;
```

Debe existir un evento `TECNICA`, `EXITO`, con el `actor_id` del usuario.

### 7.2 Inicio exitoso - Administrador Escolar

Usar:

```json
{
  "correo": "admin.escolar@example.com",
  "contrasena": "AdminEscolar1!"
}
```

Esperado:

- HTTP `200`.
- `rol` igual a `ADMIN_ESCOLAR`.
- `institucion_id` igual al ID de `Institución de Prueba`.
- La institución incluida en el perfil tiene estado `ACTIVA`.

### 7.3 Inicio con contraseña incorrecta

```json
{
  "correo": "admin.escolar@example.com",
  "contrasena": "Incorrecta1!"
}
```

Esperado:

- HTTP `401`.
- Respuesta con:

```json
{
  "error": {
    "codigo": "AUTENTICACION_FALLIDA",
    "mensaje": "Credenciales inválidas.",
    "detalles": {}
  }
}
```

Revisar:

```sql
SELECT correo, intentos_fallidos, bloqueado_hasta
FROM dbo.cuentas_usuario
WHERE correo = 'admin.escolar@example.com';

SELECT TOP 10 tipo, resultado, actor_id, detalle
FROM dbo.auditoria_eventoauditoria
WHERE tipo = 'INTENTO_INGRESO_FALLIDO'
ORDER BY id DESC;
```

Debe aumentar `intentos_fallidos` y aparecer un evento `FALLO`.

### 7.4 Tercer intento incorrecto y bloqueo temporal

Repetir la prueba anterior hasta completar tres fallos consecutivos.

En el tercer fallo se espera:

- HTTP `401`.
- `intentos_fallidos = 3`.
- `bloqueado_hasta` aproximadamente 15 minutos en el futuro.
- Evento de auditoría `INTENTO_INGRESO_FALLIDO`.

Consulta:

```sql
SELECT correo, intentos_fallidos, bloqueado_hasta
FROM dbo.cuentas_usuario
WHERE correo = 'admin.escolar@example.com';
```

### 7.5 Intento mientras la cuenta está bloqueada

Usar incluso la contraseña correcta:

```json
{
  "correo": "admin.escolar@example.com",
  "contrasena": "AdminEscolar1!"
}
```

Esperado:

- HTTP `401`.
- Mensaje indicando que la cuenta está bloqueada temporalmente.
- Evento `INGRESO_BLOQUEADO`.
- No se crea una sesión válida.

Para desbloquear manualmente el usuario de prueba:

```powershell
docker compose exec app python manage.py shell -c "from apps.cuentas.models import Usuario; u=Usuario._base_manager.get(correo='admin.escolar@example.com'); u.intentos_fallidos=0; u.bloqueado_hasta=None; u.save(update_fields=['intentos_fallidos','bloqueado_hasta'])"
```

### 7.6 Cuenta suspendida o bloqueada permanentemente

Modificar temporalmente el estado:

```powershell
docker compose exec app python manage.py shell -c "from apps.cuentas.models import Usuario; u=Usuario._base_manager.get(correo='admin.escolar@example.com'); u.estado='SUSPENDIDA'; u.save(update_fields=['estado'])"
```

Intentar ingresar con la contraseña correcta.

Esperado:

- HTTP `401`.
- Mensaje `La cuenta no está disponible.`
- Evento `INGRESO_RECHAZADO`.

Restaurar:

```powershell
docker compose exec app python manage.py shell -c "from apps.cuentas.models import Usuario; u=Usuario._base_manager.get(correo='admin.escolar@example.com'); u.estado='ACTIVA'; u.save(update_fields=['estado'])"
```

### 7.7 Correo inexistente

```json
{
  "correo": "no-existe@example.com",
  "contrasena": "Cualquier1!"
}
```

Esperado:

- HTTP `401`.
- Mensaje genérico.
- No debe revelar si el correo existe.
- No debe crearse un evento con `actor_id` de un usuario inexistente.

### 7.8 Payload inválido

Enviar:

```json
{
  "correo": "no-es-un-correo",
  "contrasena": ""
}
```

Esperado:

- HTTP `400`.
- Formato:

```json
{
  "error": {
    "codigo": "INVALID",
    "mensaje": "La solicitud no es válida.",
    "detalles": {}
  }
}
```

Los detalles deben identificar los campos inválidos.

## 8. Sesión y perfil

### 8.1 Perfil sin autenticación

```http
GET {{base_url}}/api/v1/autenticacion/perfil/
```

Esperado:

- HTTP `403`.
- No se devuelve información de usuario.

### 8.2 Perfil autenticado

Primero iniciar sesión y conservar las cookies. Después:

```http
GET {{base_url}}/api/v1/autenticacion/perfil/
```

Esperado:

- HTTP `200`.
- Usuario actual.
- Rol actual.
- Institución actual y su estado.
- `requiere_cambio_contrasena`.

No se debe poder cambiar el usuario enviando un `usuario_id` en la URL o body.

Revisar:

```sql
SELECT id, correo, rol, institucion_id, estado, contrasena_temporal
FROM dbo.cuentas_usuario
WHERE correo = 'admin.escolar@example.com';
```

### 8.3 Cierre de sesión

Con la sesión autenticada:

```http
POST {{base_url}}/api/v1/autenticacion/cerrar-sesion/
```

Esperado:

- HTTP `200`.
- Mensaje de sesión cerrada.
- La cookie deja de autenticar la sesión.
- Un nuevo `GET /perfil/` devuelve HTTP `403`.

Revisar auditoría:

```sql
SELECT TOP 10 tipo, resultado, actor_id, fecha
FROM dbo.auditoria_eventoauditoria
WHERE tipo = 'CIERRE_SESION'
ORDER BY id DESC;
```

## 9. Cambio de contraseña temporal

### 9.1 Cambio exitoso

Iniciar sesión como `temporal@example.com` con:

```json
{
  "correo": "temporal@example.com",
  "contrasena": "Temporal1!"
}
```

La respuesta debe indicar:

```json
"requiere_cambio_contrasena": true
```

Con esa misma sesión:

```http
POST {{base_url}}/api/v1/autenticacion/cambiar-contrasena-temporal/
```

```json
{
  "contrasena_actual": "Temporal1!",
  "nueva_contrasena": "NuevaTemporal1!"
}
```

Esperado:

- HTTP `200`.
- `contrasena_temporal = 0`.
- `expira_temporal = NULL`.
- La nueva contraseña funciona.
- La contraseña anterior deja de funcionar.
- Evento `CAMBIO_CONTRASENA`, resultado `EXITO`.

Consulta:

```sql
SELECT correo, contrasena_temporal, expira_temporal, last_login
FROM dbo.cuentas_usuario
WHERE correo = 'temporal@example.com';
```

No se debe esperar ver la contraseña en texto plano; solo el hash de Django en la columna `password`.

### 9.2 Contraseña actual incorrecta

```json
{
  "contrasena_actual": "NoEsLaActual1!",
  "nueva_contrasena": "NuevaTemporal1!"
}
```

Esperado:

- HTTP `400`.
- Código `CONTRASENA_ACTUAL_INVALIDA`.
- No se modifica la contraseña.
- No se desactiva `contrasena_temporal`.

### 9.3 Nueva contraseña débil

```json
{
  "contrasena_actual": "Temporal1!",
  "nueva_contrasena": "12345678"
}
```

Esperado:

- HTTP `400`.
- Se informa que falta mayúscula, minúscula, número o símbolo.
- No se actualiza la base.

### 9.4 Usuario que no tiene cambio pendiente

Iniciar sesión como `admin.sistema@example.com` y llamar el endpoint.

Esperado:

- HTTP `400`.
- Mensaje `La cuenta no requiere cambio de contraseña temporal.`

## 10. Recuperación de contraseña

### 10.1 Solicitar recuperación para correo existente

Cerrar la sesión anterior o usar una ventana independiente.

```http
POST {{base_url}}/api/v1/autenticacion/solicitar-recuperacion/
Content-Type: application/json
```

```json
{
  "correo": "admin.sistema@example.com"
}
```

Esperado:

- HTTP `200`.
- Se genera un token para pruebas.
- El token visible en la respuesta es el valor en claro que debe usarse en la confirmación.

Revisar:

```sql
SELECT TOP 10
    id, usuario_id, hash_token, creado_en, expira_en, usado_en
FROM dbo.autenticacion_tokenrecuperacion
ORDER BY id DESC;
```

La base debe guardar solamente el hash, no el token visible recibido.

### 10.2 Solicitar recuperación para correo inexistente

```json
{
  "correo": "no-existe@example.com"
}
```

Esperado:

- HTTP `200`.
- Mensaje genérico igual al caso existente.
- `datos` vacío.
- No se crea una fila en `autenticacion_tokenrecuperacion`.

Esto evita enumerar usuarios.

### 10.3 Confirmar recuperación con token válido

Usar el token recibido en el caso 10.1:

```http
POST {{base_url}}/api/v1/autenticacion/confirmar-recuperacion/
```

```json
{
  "token": "<TOKEN_RECIBIDO>",
  "nueva_contrasena": "Recuperada1!"
}
```

Esperado:

- HTTP `200`.
- El usuario puede iniciar sesión con la nueva contraseña.
- `contrasena_temporal = 0`.
- `usado_en` deja de ser `NULL`.
- Evento `RECUPERACION_CONTRASENA`.

Consulta:

```sql
SELECT TOP 1
    usuario_id, creado_en, expira_en, usado_en
FROM dbo.autenticacion_tokenrecuperacion
ORDER BY id DESC;
```

### 10.4 Reutilizar token

Repetir la confirmación con el mismo token.

Esperado:

- HTTP `400`.
- Código `TOKEN_INVALIDO`.
- La contraseña no cambia nuevamente.

### 10.5 Token inventado o expirado

```json
{
  "token": "token-inexistente",
  "nueva_contrasena": "Recuperada1!"
}
```

Esperado:

- HTTP `400`.
- Código `TOKEN_INVALIDO`.
- No se actualiza ningún usuario.

Para probar expiración desde el shell:

```powershell
docker compose exec app python manage.py shell -c "from apps.autenticacion.models import TokenRecuperacion; from django.utils import timezone; TokenRecuperacion.objects.filter(usado_en__isnull=True).update(expira_en=timezone.now())"
```

Después repetir la confirmación y esperar el mismo rechazo.

## 11. Pruebas TOTP

La validación TOTP solo se activa cuando `cuentas_usuario.totp_secreto_cifrado` tiene contenido.

Para una cuenta configurada correctamente se deben probar:

1. Login sin `codigo_totp`: HTTP `401`.
2. Login con código incorrecto: HTTP `401`.
3. Login con código vigente: HTTP `200`.
4. Revisar evento `INTENTO_TOTP_FALLIDO` en los casos fallidos.

La clave de cifrado debe estar configurada en `FIELD_ENCRYPTION_KEY`. No guardar secretos TOTP en texto plano ni en este archivo.

## 12. Tablas que se deben revisar

### Usuarios

```sql
SELECT
    id, correo, rol, institucion_id, estado,
    intentos_fallidos, bloqueado_hasta,
    contrasena_temporal, expira_temporal,
    last_login, creado_en
FROM dbo.cuentas_usuario
ORDER BY id;
```

Esperado:

- contraseñas almacenadas como hashes;
- intentos incrementados en fallos;
- bloqueo temporal después del tercer fallo;
- `last_login` actualizado después de login correcto;
- cambio temporal desactivado después de cambiar contraseña.

### Instituciones

```sql
SELECT
    id, nombre, ruc, correo, estado,
    creada_por_id, aprobada_por_id,
    creada_en, aprobada_en
FROM dbo.instituciones_institucion
ORDER BY id;
```

Para `ADMIN_ESCOLAR`, el estado debe ser `ACTIVA` si se usan los permisos de administrador escolar.

### Tokens de recuperación

```sql
SELECT
    id, usuario_id, hash_token,
    creado_en, expira_en, usado_en
FROM dbo.autenticacion_tokenrecuperacion
ORDER BY id DESC;
```

Esperado:

- `hash_token` no coincide con el token devuelto por la API;
- tokens usados tienen `usado_en`;
- tokens expirados no pueden utilizarse.

### Auditoría

```sql
SELECT TOP 100
    id, institucion_id, secuencia, categoria,
    tipo, actor_id, resultado, detalle,
    fecha, hash_anterior, hash_propio
FROM dbo.auditoria_eventoauditoria
ORDER BY id DESC;
```

Esperado:

- eventos de autenticación con `categoria = TECNICA`;
- `resultado` `EXITO` o `FALLO`;
- `hash_anterior` del evento siguiente coincide con `hash_propio` del anterior;
- `hash_propio` tiene 64 caracteres hexadecimales;
- los eventos no se actualizan ni eliminan.

Comprobar la cadena por secuencia:

```sql
SELECT
    institucion_id, secuencia, hash_anterior, hash_propio
FROM dbo.auditoria_eventoauditoria
ORDER BY institucion_id, secuencia;
```

## 13. Casos que no deben pasar

| Caso | Resultado esperado |
|---|---|
| Ver perfil sin sesión | HTTP 403 |
| Usar contraseña incorrecta | HTTP 401 |
| Repetir tres fallos | Cuenta bloqueada 15 minutos |
| Usar una cuenta suspendida | HTTP 401 |
| Cambiar contraseña sin estar autenticado | HTTP 403 |
| Cambiar contraseña de una cuenta no temporal | HTTP 400 |
| Nueva contraseña sin complejidad | HTTP 400 |
| Reutilizar token de recuperación | HTTP 400 |
| Usar token expirado | HTTP 400 |
| Enviar campos inesperados | Deben ignorarse o rechazarse sin modificar otros usuarios |
| Enviar `institucion_id` ajeno | No debe cambiar el contexto del usuario |
| Leer contraseña desde la API | Nunca debe aparecer |
| Modificar auditoría desde SQL | Debe rechazar `UPDATE` y `DELETE` por el trigger |

## 14. Consulta rápida de salud

```powershell
curl.exe -k -i https://localhost:8443/salud/
curl.exe -k -i https://localhost:8443/api/schema/
curl.exe -k -i https://localhost:8443/api/docs/
```

Esperado:

- `/salud/`: HTTP `200` y `{"estado":"ok"}`;
- `/api/schema/`: HTTP `200`;
- `/api/docs/`: HTTP `200`.

## 15. Cómo evaluar los resultados

Para cada caso guardar:

1. request enviado;
2. respuesta JSON;
3. código HTTP;
4. cookies recibidas;
5. hora de ejecución;
6. consulta SQL ejecutada;
7. filas modificadas o creadas;
8. evento de auditoría correspondiente.

Un caso solo se considera correcto cuando coinciden las tres capas:

```text
HTTP + estado de sesión + estado de la base de datos
```

Ejemplo de login fallido correcto:

```text
HTTP 401
+ intentos_fallidos incrementado
+ evento TECNICA/FALLO
```

## 16. Plan después de probar este bloque

### Paso 1: corregir resultados del Bloque A

- resolver cualquier diferencia entre HTTP y base de datos;
- revisar bloqueo, expiración y reutilización de tokens;
- revisar la cadena de hashes;
- añadir pruebas automatizadas para los casos que fallen;
- no avanzar si existe una fuga de información o un bypass de sesión.

### Paso 2: permisos y aislamiento

Con cuentas autenticadas, probar los permisos reutilizables:

- `ADMIN_SISTEMA`;
- `ADMIN_ESCOLAR` con institución activa;
- institución suspendida;
- usuario de otra institución;
- usuario con cambio de contraseña pendiente.

### Paso 3: endpoints de instituciones

Implementar y probar:

- perfil de institución;
- cursos;
- puertas;
- flujo de aprobación;
- aislamiento por `institucion_id`.

### Paso 4: cuentas y estudiantes

Implementar:

- usuarios;
- estudiantes;
- relaciones padre-estudiante;
- bloqueo y desbloqueo administrativo.

### Paso 5: cuidadores y notificaciones

Implementar:

- solicitud de cuidador;
- aprobación escolar;
- generación de credenciales temporales;
- persistencia de `Notificacion`.

### Paso 6: WebSocket

Probar:

- handshake autenticado;
- presencia;
- notificación nueva;
- marcar como leída;
- desconexión;
- entrega por grupo de usuario e institución.

### Paso 7: auditoría

Comprobar que cada operación relevante genere:

- categoría correcta;
- actor correcto;
- institución correcta;
- hash encadenado;
- detalle sin secretos.

### Paso 8: QR y retiros

Dejar para después de validar la autenticación, permisos, institución, cuidadores y notificaciones:

- pases estáticos;
- sesiones dinámicas;
- validación de QR;
- confirmación de retiro;
- historial operativo.

## 17. Comando recomendado para repetir la validación técnica

```powershell
docker compose up -d --build app
docker compose exec app python manage.py check
docker compose exec app python manage.py makemigrations --check --dry-run
docker compose exec app python manage.py spectacular --file /tmp/schema.yml --validate
docker compose exec app python manage.py showmigrations
```

No se deben considerar terminadas las pruebas únicamente porque Swagger devuelva HTTP 200: también deben coincidir la sesión, la auditoría y las tablas modificadas.
