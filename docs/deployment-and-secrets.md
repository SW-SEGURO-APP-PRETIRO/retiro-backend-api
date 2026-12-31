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
   - **SQL Server (`MSSQL_SA_PASSWORD` y las 10 `DB_*_PASSWORD`):** mínimo 8 caracteres (recomendado ≥ 24) combinando mayúsculas, minúsculas, dígitos y símbolos, todos distintos entre sí. Además de las 9 credenciales de servicio, incluye `DB_AUDITORIA_MIGRATOR_PASSWORD` (usuario `usr_auditoria_migrator`), usada únicamente por el contenedor one-shot `ms-auditoria-migrate` para aplicar migraciones DDL en `db_auditoria` mientras `usr_auditoria` opera sin `db_owner`.
   - **URIs (`REDIS_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, `MINIO_ROOT_PASSWORD`):** evitar caracteres reservados de URL (`@ : / # ? %`) para no romper `REDIS_URL`, `RABBITMQ_URL` ni `MC_HOST_local`.
   - **Django (`MS_*_SECRET_KEY`):** una clave única de ≥ 50 caracteres por cada microservicio.
   - **`INTERNAL_SERVICE_TOKEN`:** mínimo 32 caracteres aleatorios (recomendado 64 hex); `ms-auth` y `ms-cuidadores` fallan al arrancar si tiene menos de 32 caracteres.
   - **Correo SMTP (`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `PASSWORD_RESET_URL`):** siempre sobre TLS (`EMAIL_USE_TLS = True` no es desactivable). Si `EMAIL_HOST` queda vacío, `ms-auth` arranca pero el alta de cuentas y la recuperación devuelven `503`.
   - **Observabilidad (`GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`):** obligatoria cuando se usa `docker-compose.observability.yml`.

### 1.3 Generar llaves criptográficas y TLS de SQL Server fuera del repositorio

- **En desarrollo local:**

  ```bash
  python3 scripts/generar_secretos_locales.py
  ```

  Crea en `./shared/keys/` (o solo los archivos nuevos usando `--faltantes` si ya existen llaves previas):
  - `jwt_private.pem`, `jwt_public.pem`, `fernet.key`, `hmac_autorizaciones.key` y `hmac_pases.key`
  - `sqlserver_ca.pem` (CA del proyecto), `sqlserver_ca.key` (clave privada de la CA; **nunca** se monta en contenedores), `sqlserver.pem` (certificado del servidor firmado por la CA con `CN=sqlserver` y `SAN=DNS:sqlserver, DNS:localhost`) y `sqlserver.key` (clave privada de `sqlserver`)

  Asigna permisos `0700` a la carpeta, `0600` a las llaves privadas/simétricas y `0644` a claves/certificados públicos, sin imprimir nunca secretos.

- **En servidor/producción:** guardar las llaves y certificados fuera del árbol del repositorio, mantener `sqlserver_ca.key` fuera de línea en una bóveda segura (nunca montarla en Compose) y apuntar las rutas en `.env`:

  ```bash
  python3 scripts/generar_secretos_locales.py --dir /etc/retiro-backend/secrets
  ```

  ```dotenv
  JWT_PUBLIC_KEY_FILE=/etc/retiro-backend/secrets/jwt_public.pem
  JWT_PRIVATE_KEY_FILE=/etc/retiro-backend/secrets/jwt_private.pem
  HMAC_AUTORIZACIONES_KEY_FILE=/etc/retiro-backend/secrets/hmac_autorizaciones.key
  HMAC_PASES_KEY_FILE=/etc/retiro-backend/secrets/hmac_pases.key
  FERNET_KEY_FILE=/etc/retiro-backend/secrets/fernet.key
  SQLSERVER_CA_CERT_FILE=/etc/retiro-backend/secrets/sqlserver_ca.pem
  SQLSERVER_TLS_CERT_FILE=/etc/retiro-backend/secrets/sqlserver.pem
  SQLSERVER_TLS_KEY_FILE=/etc/retiro-backend/secrets/sqlserver.key
  ```

### 1.4 Endurecimiento obligatorio en producción

Antes de exponer el gateway en un servidor público, configurar en `.env`:

```dotenv
DJANGO_DEBUG=false
DB_ENCRYPT=true
DB_TRUST_SERVER_CERTIFICATE=false
DB_SERVER_CERTIFICATE=

GATEWAY_SITE_ADDRESS=api.tudominio.edu.ec
GATEWAY_TLS=admin@tudominio.edu.ec
GATEWAY_BIND_ADDRESS=0.0.0.0
GATEWAY_HOST_PORT=443
```

Cómo funciona la validación TLS hacia SQL Server:
- El servicio `sqlserver` monta `sqlserver.pem` y `sqlserver.key` como secretos de Compose y los carga mediante `sql-init/mssql.conf` (`network.tlscert`, `network.tlskey`, `tlsprotocols = 1.2`, `forceencryption = 1`) usando `sql-init/start-sqlserver.sh` (que aplica permisos `0600` para el usuario `mssql` y suelta privilegios antes de iniciar `sqlservr`).
- Todos los microservicios, workers y `ms-auditoria-migrate` montan `sqlserver_ca.pem` en `/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt` (solo lectura) y su entrypoint compartido (`shared/docker-entrypoint.sh`) la instala en el almacén de confianza del contenedor (`update-ca-certificates`) al arrancar.
- Dejar `DB_SERVER_CERTIFICATE` **vacía** junto con `DB_ENCRYPT=true` y `DB_TRUST_SERVER_CERTIFICATE=false`: el atributo `ServerCertificate` del driver ODBC 18 espera el certificado exacto del servidor con `Encrypt=strict` (no una CA); con `Encrypt=yes;TrustServerCertificate=no` el driver verifica la cadena contra la CA instalada en el almacén del sistema y exige que el nombre del host (`sqlserver`) coincida con el certificado. **Nunca** usar `DB_TRUST_SERVER_CERTIFICATE=true` en producción porque omite la comprobación de identidad del servidor.

Controles de red obligatorios:
- En local `.env.example` mantiene `GATEWAY_BIND_ADDRESS=127.0.0.1` y `GATEWAY_HOST_PORT=8443`; en producción fijar `GATEWAY_BIND_ADDRESS=0.0.0.0` y `GATEWAY_HOST_PORT=443` para que el gateway escuche fuera de loopback.
- Abrir en el firewall del host **únicamente el puerto `443/tcp`**. Compose no publica el puerto `80` (`auto_https disable_redirects` en `gateway/Caddyfile`), por lo que Caddy obtiene y renueva el certificado ACME por el puerto `443` mediante el reto **TLS-ALPN-01**.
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

4. Verificar contenedores `healthy` y terminación correcta de `sql-init`, `ms-auditoria-migrate` y `minio-init`:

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
| `fernet_key` | Archivo montado `/run/secrets/fernet_key` | `ms-auth` (TOTP), `ms-identidades` (foto de padre), `ms-estudiantes`, `ms-cuidadores` y `ms-retiros` (evidencia de entrega). `ms-retiros-worker`, `ms-retiros-retencion` y `ms-retiros-avisos` no la montan | Git, imagen Docker, BD, logs |
| `hmac_autorizaciones_key` | Archivo montado `/run/secrets/hmac_autorizaciones_key` | Solo `ms-cuidadores` y su worker `ms-cuidadores-retencion` | Git, imagen Docker, BD, logs |
| `hmac_pases_key` | Archivo montado `/run/secrets/hmac_pases_key` | `ms-retiros` y `ms-retiros-worker` firman los pases QR. `ms-retiros-retencion` la monta solo para arrancar; no firma. `ms-retiros-avisos` no la monta | Git, imagen Docker, BD, logs |
| `sqlserver_tls_key` / `sqlserver_tls_cert` | Secretos Compose `/run/secrets/sqlserver_tls_*` | Solo `sqlserver` (copiados a `/tmp/sqlserver-tls/` en arranque) | Git, imagen Docker, volumen `sqlserver_data`, logs |
| `sqlserver_ca.pem` / `sqlserver_ca.key` | `sqlserver_ca.pem` montado `:ro` en `/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt`; `sqlserver_ca.key` fuera de Compose | Todos los microservicios, workers y `ms-auditoria-migrate` (solo `.pem`) | Nunca montar `sqlserver_ca.key` en contenedores ni versionar en Git |
| `INTERNAL_SERVICE_TOKEN` | Variable `.env` (≥ 32 chars) | `ms-auth`, `ms-instituciones`, `ms-identidades`, `ms-cuidadores`, `ms-retiros` y `ms-retiros-retencion` (lee el plazo) | Git, gateway, frontend/móvil |
| `MS_*_SECRET_KEY` (9) | Variables `.env` | Cada microservicio respectivo | Compartir entre servicios o Git |
| `MSSQL_SA_PASSWORD` y `DB_*_PASSWORD` (10) | Variables `.env` | `sqlserver`, `sql-init`, cada microservicio en su propia BD y `ms-auditoria-migrate` (`DB_AUDITORIA_MIGRATOR_PASSWORD` / `usr_auditoria_migrator`) | Git, logs, `argv` (`SQLCMDPASSWORD` por env) |
| `REDIS_PASSWORD` | Variable `.env` | `redis` (vía `/tmp/redis.conf` modo `0600`) y microservicios | `argv` de procesos, Git |
| `RABBITMQ_DEFAULT_PASS` | Variable `.env` | `rabbitmq`, microservicios y workers | Git, logs |
| `MINIO_ROOT_PASSWORD` | Variable `.env` | `minio`, `minio-init` (`MC_HOST_local`), servicios con fotos/evidencias | `argv` de `mc`, Git |
| `EMAIL_HOST_PASSWORD` | Variable `.env` | Solo `ms-auth` | Git, otros servicios |
| `FCM_CREDENTIALS_PATH` | Archivo JSON montado (solo lectura) | `ms-notificaciones`, `ms-notificaciones-worker` | Git, imagen Docker |
| `GRAFANA_ADMIN_PASSWORD` | Variable `.env` | Solo `grafana` (`docker-compose.observability.yml`) | Git, Compose |

### 2.2 Procedimientos de rotación

1. **Contraseñas de base de datos por microservicio y migrador (`DB_*_PASSWORD`, 10 variables):**
   - Actualizar la variable `DB_<SERVICIO>_PASSWORD` (o `DB_AUDITORIA_MIGRATOR_PASSWORD`) en `.env`.
   - Ejecutar la inicialización idempotente (aplica `ALTER LOGIN` sin borrar datos):
     ```bash
     docker compose run --rm sql-init
     ```
   - Recrear el servicio afectado (y sus workers, si tiene):
     ```bash
     docker compose up -d --force-recreate <servicio> [<servicio>-worker]
     ```
   - Si se rotó `DB_AUDITORIA_MIGRATOR_PASSWORD` (`usr_auditoria_migrator`), comprobar la conexión ejecutando el contenedor one-shot de migración después de `sql-init`:
     ```bash
     docker compose run --rm ms-auditoria-migrate
     ```

2. **Par de llaves JWT RS256 (`jwt_private.pem` / `jwt_public.pem`):**
   - Generar un nuevo par RSA 2048+ bits en una ruta temporal con permisos `0600`/`0644`.
   - Reemplazar los archivos apuntados por `JWT_PRIVATE_KEY_FILE` y `JWT_PUBLIC_KEY_FILE`.
   - Recrear `ms-auth` y todos los servicios consumidores:
     ```bash
     docker compose up -d --force-recreate ms-auth ms-auth-worker ms-auth-avisos ms-instituciones ms-identidades ms-identidades-worker ms-estudiantes ms-cuidadores ms-cuidadores-worker ms-cuidadores-retencion ms-retiros ms-retiros-worker ms-retiros-avisos ms-auditoria ms-auditoria-worker ms-notificaciones ms-notificaciones-worker ms-alertas-worker
     ```
   - **Impacto esperado:** todos los `access` y `refresh` firmados con la clave anterior quedan rechazados de inmediato; los usuarios deberán volver a autenticarse. En caso de compromiso de `jwt_private.pem`, ejecutar esta rotación inmediatamente.

3. **Token interno entre microservicios (`INTERNAL_SERVICE_TOKEN`):**
   - Generar un nuevo valor aleatorio de ≥ 32 bytes (`python3 -c "import secrets; print(secrets.token_hex(32))"`).
   - Actualizar `INTERNAL_SERVICE_TOKEN` en `.env`.
   - Recrear simultáneamente los servicios que lo intercambian (`ms-auth`, `ms-instituciones`, `ms-identidades`, `ms-cuidadores`, `ms-retiros`, `ms-retiros-retencion`) en una ventana breve de mantenimiento.

4. **Llave Fernet (`fernet.key`):**
   - **Precaución crítica:** `fernet.key` cifra secretos TOTP en `db_auth`, correos temporales en `PropuestaFijo` (`db_cuidadores`) y fotografías/evidencias en MinIO/S3 (`ms-identidades`, `ms-estudiantes`, `ms-cuidadores`, `ms-retiros`). **Nunca** sobrescribir `fernet.key` directamente sin re-cifrar antes los registros y objetos existentes, pues se volverían ilegibles.
   - Procedimiento seguro: respaldar la llave actual en bóveda cifrada -> ejecutar un proceso de re-cifrado con `cryptography.fernet.MultiFernet([Fernet(nueva), Fernet(anterior)])` sobre secretos TOTP, propuestas activas y objetos en `documentos-identidad`/`evidencias-retiro` -> reemplazar el archivo `FERNET_KEY_FILE` por la nueva llave -> recrear los servicios consumidores -> verificar lectura de prueba antes de destruir la llave anterior.

5. **Claves HMAC (`hmac_autorizaciones.key` y `hmac_pases.key`):**
   - **Precaución crítica:** `hmac_autorizaciones.key` firma las filas de `AutorizacionCuidador` y las huellas de correo en `PropuestaFijo` (solo `ms-cuidadores`); `hmac_pases.key` firma los pases QR emitidos por `ms-retiros`.
   - Procedimiento seguro para `hmac_autorizaciones.key`: entrar en ventana de mantenimiento -> re-calcular las firmas HMAC vigentes con la nueva clave (≥ 32 bytes) dentro de una transacción verificada -> actualizar `HMAC_AUTORIZACIONES_KEY_FILE` -> recrear `ms-cuidadores` -> ejecutar verificación de integridad.
   - Procedimiento seguro para `hmac_pases.key`: rotar fuera del horario de retiro (o tras vencer los pases vigentes), reemplazar `HMAC_PASES_KEY_FILE` y recrear `ms-retiros` y `ms-retiros-worker` a la vez: con llaves distintas, el worker no podría anular los pases nuevos. Recrear también `ms-retiros-retencion`: monta el archivo para arrancar y no firma.

6. **Certificado TLS de SQL Server (`sqlserver.pem` / `sqlserver.key`) y CA (`sqlserver_ca.pem`):**
   - **Rotación rutinaria del certificado del servidor (misma CA):** emitir un nuevo par `sqlserver.pem`/`sqlserver.key` firmado por `sqlserver_ca.key` con `CN=sqlserver` y `SAN=DNS:sqlserver, DNS:localhost`, reemplazar los archivos apuntados por `SQLSERVER_TLS_CERT_FILE` y `SQLSERVER_TLS_KEY_FILE` (modo `0644`/`0600`) y recrear `sqlserver`:
     ```bash
     docker compose up -d --force-recreate sqlserver
     ```
   - **Rotación de la CA del proyecto:** concatenar temporalmente la CA anterior y la nueva en `SQLSERVER_CA_CERT_FILE`, recrear todos los microservicios y workers para que instalen ambas CAs en su almacén, luego reemplazar `sqlserver.pem`/`sqlserver.key` firmados por la nueva CA, recrear `sqlserver` y finalmente retirar la CA anterior de `SQLSERVER_CA_CERT_FILE` y recrear los servicios.

7. **Credenciales de infraestructura (`REDIS_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, `MINIO_ROOT_PASSWORD`, `EMAIL_HOST_PASSWORD`, `MS_*_SECRET_KEY`, `GRAFANA_ADMIN_PASSWORD`):**
   - Actualizar el secreto en `.env` y recrear el servicio de infraestructura afectado junto con los microservicios dependientes (`docker compose up -d --force-recreate`).
   - En RabbitMQ/MinIO con volúmenes persistentes existentes, actualizar también la contraseña del usuario en el volumen (`rabbitmqctl change_password` / credenciales de Silo-MinIO) antes de recrear clientes.

8. **Respuesta ante exposición accidental de un secreto:**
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
| `src/apps/instituciones/` | `services/ms-instituciones/` | Servicio + OpenAPI + Compose + horario QR configurable + pruebas `BE-1.7` (`#96`, `#113`, `#114`) en `main`; Caddy fusionado (`#97`); `#16`, `#18` y `#112` cerrados | Prueba integrada E2E del dominio a través del gateway (`#52`) | **No** (espera `#52`) |
| `src/apps/autenticacion/` | `services/ms-auth/` | Servicio + `ms-auth-worker` + `ms-auth-avisos` + Compose + pruebas `BE-1.7` (`#103`, `#109`, `#123`) en `main`; `#18` y `#21` cerrados | Prueba integrada E2E con `ms-identidades` a través del gateway (`#52`) | **No** (espera `#52`) |
| `src/apps/cuentas/` | `services/ms-identidades/` + `services/ms-estudiantes/` | Ambos servicios + `ms-identidades-worker` en `main` (`#90`, `#91`, `#94`, `#95`); PRs `#101` (`#20`) y `#106` (`#21`) en curso | Cerrar `#18`, `#20`, `#21` y pruebas integradas del dominio | **No** (espera `#20`, `#21` y cierre de `#18`) |
| `src/apps/cuidadores/` | `services/ms-cuidadores/` | Servicio + OpenAPI + Compose en `main` (`#92`); PR `#102` (`#27`) en curso | Cerrar `#27`, `#28`, `#29` y pruebas integradas con `ms-estudiantes`/`ms-auth` | **No** (espera `#27`–`#29`) |
| `src/apps/retiros/` | `services/ms-retiros/` | Servicio + workers (`ms-retiros-worker`, `ms-retiros-avisos`, `ms-retiros-retencion`) + OpenAPI en `main` (`#104`, `#111`, `#116`, `#120`–`#122`, `#124`, `#125`); `#31`–`#37` y `#119` cerrados | Prueba integrada E2E del flujo QR en puerta a través del gateway (`#52`) | **No** (espera `#52`) |
| `src/apps/chat/` | `services/ms-notificaciones/` + `services/ms-chat/` | `ms-notificaciones` (sin tablas legadas de chat, `#132`) + `ms-chat` + `ms-chat-retencion` + OpenAPI y pruebas WSS en `main` (`#126`–`#129`, `#131`); `#42`–`#44` cerrados | Prueba integrada E2E REST/WSS a través del gateway (`#52`) | **No** (espera `#52`) |
| `src/apps/auditoria/` | `services/ms-auditoria/` | Servicio + worker + `ms-auditoria-migrate` + OpenAPI (`#100`) en `main`; `#38`, `#39` y `#44` cerrados | Prueba integrada E2E de bitácora a través del gateway (`#52`) | **No** (espera `#52`) |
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
