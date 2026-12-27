# Guía de despliegue reproducible, rotación de secretos y retiro de `src/` (`BE-5.5`, `#49`)

Este documento define el procedimiento operativo reproducible para desplegar `retiro-backend-api`, gestionar y rotar todos los secretos fuera de Git y de las bases de datos, y retirar progresivamente el código monolítico heredado en `src/apps/` sin regresiones.

---

## 1. Despliegue reproducible

### 1.1 Requisitos previos

- **Docker Engine** y **Docker Compose v2** (`docker compose version`).
- **Python 3.12+** (solo para ejecutar `scripts/generar_secretos_locales.py` en el host si no se aprovisionan llaves desde un gestor externo).
- Acceso de red saliente en el host para construir imágenes y, si se usa correo SMTP o FCM, salida desde el contenedor `ms-auth` / `ms-notificaciones` hacia el proveedor externo.
- **Regla cero secretos en Git:** `.gitignore` y `.dockerignore` excluyen `.env`, `shared/keys/`, `secrets/`, `*.pem` y `*.key`. El job `secretos` (`gitleaks`) en `.github/workflows/ci.yml` bloquea cualquier commit que filtre credenciales.

### 1.2 Preparar variables de entorno (`.env`)

1. Copiar la plantilla y asignar permisos restrictivos:

   ```bash
   cp .env.example .env
   chmod 600 .env
   ```

2. Reemplazar **todos** los valores de ejemplo en `.env` por secretos únicos generados aleatoriamente:
   - **SQL Server (`MSSQL_SA_PASSWORD` y las 9 `DB_*_PASSWORD`):** mínimo 8 caracteres (recomendado ≥ 24) combinando mayúsculas, minúsculas, dígitos y símbolos, todos distintos entre sí.
   - **URIs (`REDIS_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, `MINIO_ROOT_PASSWORD`):** evitar caracteres reservados de URL (`@ : / # ? %`) para no romper `REDIS_URL`, `RABBITMQ_URL` ni `MC_HOST_local`.
   - **Django (`MS_*_SECRET_KEY`):** una clave única de ≥ 50 caracteres por cada microservicio.
   - **`INTERNAL_SERVICE_TOKEN`:** mínimo 32 caracteres aleatorios (recomendado 64 hex); `ms-auth` y `ms-cuidadores` fallan al arrancar si tiene menos de 32 caracteres.
   - **Correo SMTP (`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `PASSWORD_RESET_URL`):** siempre sobre TLS (`EMAIL_USE_TLS = True` no es desactivable). Si `EMAIL_HOST` queda vacío, `ms-auth` arranca pero el alta de cuentas y la recuperación devuelven `503`.
   - **Observabilidad (`GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`):** obligatoria cuando se usa `docker-compose.observability.yml`.

### 1.3 Generar llaves criptográficas fuera del repositorio

- **En desarrollo local:**

  ```bash
  python3 scripts/generar_secretos_locales.py
  ```

  Crea `./shared/keys/{jwt_private.pem, jwt_public.pem, fernet.key, hmac_autorizaciones.key}` con permisos `0700` en la carpeta y `0600` en las llaves privadas/simétricas (`0644` en `jwt_public.pem`), sin imprimir nunca su contenido.

- **En servidor/producción:** guardar las llaves fuera del árbol del repositorio y apuntar las rutas `*_KEY_FILE` en `.env`:

  ```bash
  python3 scripts/generar_secretos_locales.py --dir /etc/retiro-backend/secrets
  ```

  ```dotenv
  JWT_PUBLIC_KEY_FILE=/etc/retiro-backend/secrets/jwt_public.pem
  JWT_PRIVATE_KEY_FILE=/etc/retiro-backend/secrets/jwt_private.pem
  HMAC_AUTORIZACIONES_KEY_FILE=/etc/retiro-backend/secrets/hmac_autorizaciones.key
  FERNET_KEY_FILE=/etc/retiro-backend/secrets/fernet.key
  ```

### 1.4 Endurecimiento obligatorio en producción

Antes de exponer el gateway en un servidor público, configurar en `.env`:

```dotenv
DJANGO_DEBUG=false
DB_ENCRYPT=true
DB_TRUST_SERVER_CERTIFICATE=false
DB_SERVER_CERTIFICATE=/ruta/al/certificado-ca-sqlserver.pem

GATEWAY_SITE_ADDRESS=api.tudominio.edu.ec
GATEWAY_TLS=admin@tudominio.edu.ec
GATEWAY_HOST_PORT=443
```

Controles de red obligatorios:
- Abrir en el firewall del host **únicamente el puerto `443/tcp`** (y `80/tcp` si Caddy usa reto ACME HTTP-01).
- Mantener `sqlserver`, `redis`, `rabbitmq`, `minio`, todos los microservicios y workers exclusivamente en `backend_internal` (`internal: true`), **sin** cargar `docker-compose.local-tools.yml` en producción.
- Confirmar que el gateway Caddy bloquea `/api/v1/*/internos/*` y `/metrics*` con `403`, exige `TLS 1.3` (`protocols tls1.3`), envía `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` y aplica rate limiting (`gateway/Caddyfile`).

### 1.5 Arranque y verificación

1. Validar la configuración resuelta (falla cerrado si falta cualquier variable requerida):

   ```bash
   docker compose config --quiet
   ```

2. Construir y levantar la pila base y los microservicios registrados:

   ```bash
   docker compose up -d --build
   ```

3. (Opcional) Levantar la pila de observabilidad (Prometheus + Grafana en `127.0.0.1` loopback):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
   ```

4. Verificar contenedores `healthy` y terminación correcta de `sql-init` y `minio-init`:

   ```bash
   docker compose ps
   ```

5. Comprobar el gateway con TLS 1.3 y cabeceras de seguridad:

   ```bash
   curl -k --tlsv1.3 -i https://127.0.0.1:${GATEWAY_HOST_PORT:-8443}/health
   ```

6. Crear el primer `ADMIN_SISTEMA` (único mecanismo permitido; no existe endpoint HTTP para ello):

   ```bash
   docker compose exec ms-auth python manage.py crear_admin_sistema \
     --correo admin@tudominio.edu.ec \
     --cedula 1710034065 \
     --nombres Ana \
     --apellidos Paz
   ```

---

## 2. Inventario y rotación de secretos

### 2.1 Inventario completo

| Secreto | Origen / montaje | Servicios que lo consumen | Nunca guardar en |
|---|---|---|---|
| `jwt_private_key` | Archivo montado `/run/secrets/jwt_private_key` | Solo `ms-auth` | Git, imagen Docker, BD, logs |
| `jwt_public_key` | Archivo montado `/run/secrets/jwt_public_key` | Todos los microservicios y workers | — (clave pública; igual fuera de Git por higiene) |
| `fernet_key` | Archivo montado `/run/secrets/fernet_key` | `ms-auth` (TOTP), `ms-estudiantes`, `ms-cuidadores`, `ms-retiros` | Git, imagen Docker, BD, logs |
| `hmac_autorizaciones_key` | Archivo montado `/run/secrets/hmac_autorizaciones_key` | `ms-cuidadores`, `ms-retiros` | Git, imagen Docker, BD, logs |
| `INTERNAL_SERVICE_TOKEN` | Variable `.env` (≥ 32 chars) | `ms-auth`, `ms-instituciones`, `ms-identidades`, `ms-cuidadores`, `ms-retiros` | Git, gateway, frontend/móvil |
| `MS_*_SECRET_KEY` (9) | Variables `.env` | Cada microservicio respectivo | Compartir entre servicios o Git |
| `MSSQL_SA_PASSWORD` y `DB_*_PASSWORD` (9) | Variables `.env` | `sqlserver`, `sql-init` y cada microservicio en su propia BD | Git, logs, `argv` (`SQLCMDPASSWORD` por env) |
| `REDIS_PASSWORD` | Variable `.env` | `redis` (vía `/tmp/redis.conf` modo `0600`) y microservicios | `argv` de procesos, Git |
| `RABBITMQ_DEFAULT_PASS` | Variable `.env` | `rabbitmq`, microservicios y workers | Git, logs |
| `MINIO_ROOT_PASSWORD` | Variable `.env` | `minio`, `minio-init` (`MC_HOST_local`), servicios con fotos/evidencias | `argv` de `mc`, Git |
| `EMAIL_HOST_PASSWORD` | Variable `.env` | Solo `ms-auth` | Git, otros servicios |
| `FCM_CREDENTIALS_PATH` | Archivo JSON montado (solo lectura) | `ms-notificaciones`, `ms-notificaciones-worker` | Git, imagen Docker |
| `GRAFANA_ADMIN_PASSWORD` | Variable `.env` | Solo `grafana` (`docker-compose.observability.yml`) | Git, Compose |

### 2.2 Procedimientos de rotación

1. **Contraseñas de base de datos por microservicio (`DB_*_PASSWORD`):**
   - Actualizar la variable `DB_<SERVICIO>_PASSWORD` en `.env`.
   - Ejecutar la inicialización idempotente (aplica `ALTER LOGIN` sin borrar datos):
     ```bash
     docker compose run --rm sql-init
     ```
   - Recrear el servicio (y sus workers, si tiene):
     ```bash
     docker compose up -d --force-recreate <servicio> [<servicio>-worker]
     ```

2. **Par de llaves JWT RS256 (`jwt_private.pem` / `jwt_public.pem`):**
   - Generar un nuevo par RSA 2048+ bits en una ruta temporal con permisos `0600`/`0644`.
   - Reemplazar los archivos apuntados por `JWT_PRIVATE_KEY_FILE` y `JWT_PUBLIC_KEY_FILE`.
   - Recrear `ms-auth` y todos los servicios consumidores:
     ```bash
     docker compose up -d --force-recreate ms-auth ms-instituciones ms-identidades ms-estudiantes ms-cuidadores ms-auditoria ms-notificaciones
     ```
   - **Impacto esperado:** todos los `access` y `refresh` firmados con la clave anterior quedan rechazados de inmediato; los usuarios deberán volver a autenticarse. En caso de compromiso de `jwt_private.pem`, ejecutar esta rotación inmediatamente.

3. **Token interno entre microservicios (`INTERNAL_SERVICE_TOKEN`):**
   - Generar un nuevo valor aleatorio de ≥ 32 bytes (`python3 -c "import secrets; print(secrets.token_hex(32))"`).
   - Actualizar `INTERNAL_SERVICE_TOKEN` en `.env`.
   - Recrear simultáneamente los servicios que lo intercambian (`ms-auth`, `ms-instituciones`, `ms-identidades`, `ms-cuidadores`, y `ms-retiros` cuando exista) en una ventana breve de mantenimiento.

4. **Llave Fernet (`fernet.key`):**
   - **Precaución crítica:** `fernet.key` cifra secretos TOTP en `db_auth`, correos temporales en `PropuestaFijo` (`db_cuidadores`) y fotografías/evidencias en MinIO/S3 (`ms-estudiantes`, `ms-cuidadores`, `ms-retiros`). **Nunca** sobrescribir `fernet.key` directamente sin re-cifrar antes los registros y objetos existentes, pues se volverían ilegibles.
   - Procedimiento seguro: respaldar la llave actual en bóveda cifrada -> ejecutar un proceso de re-cifrado con `cryptography.fernet.MultiFernet([Fernet(nueva), Fernet(anterior)])` sobre secretos TOTP, propuestas activas y objetos en `documentos-identidad`/`evidencias-retiro` -> reemplazar el archivo `FERNET_KEY_FILE` por la nueva llave -> recrear los servicios consumidores -> verificar lectura de prueba antes de destruir la llave anterior.

5. **Clave HMAC de autorizaciones (`hmac_autorizaciones.key`):**
   - **Precaución crítica:** firma las filas de `AutorizacionCuidador` y las huellas de correo en `PropuestaFijo`.
   - Procedimiento seguro: entrar en ventana de mantenimiento -> re-calcular las firmas HMAC vigentes con la nueva clave (≥ 32 bytes) dentro de una transacción verificada -> actualizar `HMAC_AUTORIZACIONES_KEY_FILE` -> recrear `ms-cuidadores` (y `ms-retiros`) -> ejecutar verificación de integridad.

6. **Credenciales de infraestructura (`REDIS_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, `MINIO_ROOT_PASSWORD`, `EMAIL_HOST_PASSWORD`, `MS_*_SECRET_KEY`, `GRAFANA_ADMIN_PASSWORD`):**
   - Actualizar el secreto en `.env` y recrear el servicio de infraestructura afectado junto con los microservicios dependientes (`docker compose up -d --force-recreate`).
   - En RabbitMQ/MinIO con volúmenes persistentes existentes, actualizar también la contraseña del usuario en el volumen (`rabbitmqctl change_password` / credenciales de Silo-MinIO) antes de recrear clientes.

7. **Respuesta ante exposición accidental de un secreto:**
   - Revocar y rotar el secreto expuesto de inmediato (no basta con borrarlo del último commit).
   - Auditar la bitácora técnica (`GET /api/v1/auditoria/`) y los logs del gateway.
   - Verificar que `gitleaks` en CI pase en verde tras limpiar el historial si aplica.

---

## 3. Plan y puerta de retiro de `src/apps/*`

### 3.1 Política obligatoria (`BE-5.5`)

- El código heredado del monolito en `src/` **no se ejecuta en producción** ni debe importarse desde `services/` o `shared/`.
- Un paquete dentro de `src/apps/*` **solo se elimina** cuando se cumplen las **cuatro condiciones** siguientes:
  1. El microservicio (o frontend) que lo reemplaza está fusionado en `main` con sus pruebas unitarias en verde.
  2. Su contrato OpenAPI (y eventos RabbitMQ / WSS si aplican) está publicado y validado en CI.
  3. El flujo completo atraviesa el gateway Caddy (`BE-5.3`) y supera sus **pruebas de integración** del dominio (y E2E cuando corresponda).
  4. Una búsqueda estática confirma cero referencias activas fuera de `src/`:
     ```bash
     rg -n "\b(from|import)\s+src\b|apps\.<modulo>" services/ shared/ gateway/ sql-init/ contracts/
     ```

### 3.2 Matriz de estado de retiro de `src/apps/*`

| Paquete legado en `src/apps/` | Reemplazo objetivo | Estado en `main` | Puerta de integración requerida antes de borrar | ¿Listo para retirar hoy? |
|---|---|---|---|---|
| `src/apps/instituciones/` | `services/ms-instituciones/` | Servicio + OpenAPI + Compose listos | Fusionar `#47` (Caddy) y cerrar `#18` (`BE-1.7`) con pruebas de integración auth/identidades/instituciones | **No** (espera `#18` y prueba integrada tras `#47`) |
| `src/apps/autenticacion/` | `services/ms-auth/` | Servicio + worker + Compose listos | Cerrar `#18` (`BE-1.7`) y `#84` (revocación completa con `ms-identidades`) | **No** (espera `#18` y `#84`) |
| `src/apps/cuentas/` | `services/ms-identidades/` + `services/ms-estudiantes/` | Ambos servicios en `main` (PRs `#90`, `#91`, `#94` pendientes en `ms-identidades`) | Cerrar `#15`, `#18`, `#19`, `#20`, `#21` y `#30` (`BE-2.7`) | **No** (comparte dominio con `ms-identidades` y `ms-estudiantes`) |
| `src/apps/cuidadores/` | `services/ms-cuidadores/` | Servicio + OpenAPI listos (PR `#92` pendiente para Compose) | Fusionar `#92` (`#45`), cerrar `#30` (`BE-2.7`) y conectar almacén MinIO/cuentas | **No** (espera `#92` y `#30`) |
| `src/apps/retiros/` | `services/ms-retiros/` | Servicio aún no implementado (`#31`–`#37`) | Implementar `ms-retiros` y cerrar `#37` (`BE-3.7`) | **No** (bloqueado por `BE-3.*`) |
| `src/apps/chat/` | `services/ms-notificaciones/` + `services/ms-chat/` | `ms-notificaciones` existe; `ms-chat` aún no existe (`#42`–`#43`) | Implementar `ms-chat` (`#42`), extraer chat (`#43`) y cerrar `#44` (`BE-4.7`) | **No** (bloqueado por `BE-4.5`–`BE-4.7`) |
| `src/apps/auditoria/` | `services/ms-auditoria/` | Servicio + worker + Compose listos | Cerrar observaciones finales de `#38`, `#39` y `#44` | **No** (espera cierre de `#38`, `#39`, `#44`) |
| `src/apps/panel_escolar/` | Repositorio `retiro-admin-web` (Vue 3) | Migración web en curso (`WEB-3.*`) | Superar pruebas de integración web (`WEB-4.1`, `WEB-4.2`) | **No** (referencia funcional para web) |
| `src/apps/panel_sistema/` | Repositorio `retiro-admin-web` (Vue 3) | Migración web en curso (`WEB-2.*`) | Superar pruebas de integración web (`WEB-4.1`, `WEB-4.2`) | **No** (referencia funcional para web) |

> Cuando se hayan retirado los 9 paquetes de `src/apps/`, se retiran también `src/config/` y `src/shared/` en el PR final de limpieza previo a `INT-3.2` (`#53`).

### 3.3 Procedimiento de retiro por dominio y reversión

1. **Retiro por dominio (en un PR dedicado):**
   - Confirmar en el issue del dominio que las pruebas de integración y contrato pasaron.
   - Ejecutar `rg -n "\b(from|import)\s+src\b" services/ shared/` para verificar cero dependencias.
   - Eliminar únicamente el subdirectorio `src/apps/<modulo>/` (y su referencia en `src/config/urls.py` / `src/config/settings.py` si sigue activo en pruebas legadas).
   - Actualizar la tabla de la sección 3.2 y verificar que el pipeline `.github/workflows/ci.yml` pasa completo.
2. **Procedimiento de reversión (rollback) en despliegue:**
   - Identificar el tag/commit previo estable en `main` (`git log -n 5 --oneline`).
   - Antes de desplegar un cambio con migraciones de base de datos, tomar respaldo de las bases SQL Server afectadas (`BACKUP DATABASE [db_<servicio>] ...`).
   - En caso de fallo tras el despliegue:
     1. Revertir al commit anterior (`git checkout <commit-estable>`).
     2. Si la nueva versión aplicó migraciones destructivas, ejecutar `python manage.py migrate <app> <migracion_anterior>` o restaurar el respaldo de `db_<servicio>`.
     3. Reconstruir y levantar la versión anterior (`docker compose up -d --build <servicio>`).
     4. Verificar `/health` de los 9 servicios y métricas de errores `5xx` en Grafana.
