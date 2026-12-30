# Inicialización de bases de datos (`sql-init`), redes internas y llaves

Este directorio aprovisiona de forma idempotente las **9 bases de datos lógicas** y los **9 logins/usuarios confinados** sobre el servicio `sqlserver` en `docker-compose.yml`, leyendo todas las contraseñas desde el entorno (`.env`) sin versionar ni reutilizar contraseñas de ejemplo de la documentación.

## Mapeo de los 9 microservicios, bases y logins confinados

| Microservicio | Base de datos | Login / Usuario | Variable de entorno |
|---|---|---|---|
| `ms-auth` | `db_auth` | `usr_auth` | `DB_AUTH_PASSWORD` |
| `ms-instituciones` | `db_instituciones` | `usr_instituciones` | `DB_INSTITUCIONES_PASSWORD` |
| `ms-identidades` | `db_identidades` | `usr_identidades` | `DB_IDENTIDADES_PASSWORD` |
| `ms-estudiantes` | `db_estudiantes` | `usr_estudiantes` | `DB_ESTUDIANTES_PASSWORD` |
| `ms-cuidadores` | `db_cuidadores` | `usr_cuidadores` | `DB_CUIDADORES_PASSWORD` |
| `ms-retiros` | `db_retiros` | `usr_retiros` | `DB_RETIROS_PASSWORD` |
| `ms-notificaciones` | `db_notificaciones` | `usr_notificaciones` | `DB_NOTIFICACIONES_PASSWORD` |
| `ms-chat` | `db_chat` | `usr_chat` | `DB_CHAT_PASSWORD` |
| `ms-auditoria` (runtime y worker) | `db_auditoria` | `usr_auditoria` *(mínimos privilegios, sin `db_owner`)* | `DB_AUDITORIA_PASSWORD` |
| `ms-auditoria-migrate` (solo migraciones) | `db_auditoria` | `usr_auditoria_migrator` (`db_owner` confinado) | `DB_AUDITORIA_MIGRATOR_PASSWORD` |

Cada login:
- Tiene `DEFAULT_DATABASE` apuntando únicamente a su propia base.
- En las 8 bases operativas tiene `db_owner` confinado exclusivamente en su base lógica, sin roles a nivel de servidor.
- En `db_auditoria` (`#38`), `usr_auditoria` **no** pertenece a `db_owner`: solo recibe `SELECT`/`INSERT` (más `UPDATE` únicamente sobre `core_ultimoeventoconocido`) y `DENY UPDATE, DELETE, ALTER` sobre `core_eventoauditoria`, impidiendo `TRUNCATE TABLE` y la alteración/borrado del trigger de inmutabilidad; las migraciones se ejecutan aparte con `usr_auditoria_migrator` en el servicio one-shot `ms-auditoria-migrate`.
- Bloquea conexiones por `guest` en la base (`REVOKE CONNECT FROM [guest]`).

## Aislamiento de red y montaje de secretos (`BE-5.2`)

- **Redes:** `sqlserver`, `sql-init`, `redis`, `rabbitmq`, `minio`, `minio-init` y los microservicios residen únicamente en `backend_internal` (`internal: true`), sin puertos publicados al host. Solo `gateway` y `ms-auth` pertenecen también a `edge`. `gateway` expone `${GATEWAY_BIND_ADDRESS:-127.0.0.1}:${GATEWAY_HOST_PORT:-8443}:443` (loopback por defecto en local; `0.0.0.0:443` en producción); `ms-auth` no publica puertos y la usa para salir al servidor de correo.
- **Herramientas locales opcionales:** si necesitas abrir SSMS/DBeaver o las consolas web de RabbitMQ/MinIO en tu máquina, levanta con el overlay opt-in (vinculado solo a `127.0.0.1`; puertos parametrizables mediante `DB_HOST_PORT`, `RABBITMQ_MGMT_HOST_PORT` y `MINIO_CONSOLE_HOST_PORT` en `.env`):

  ```bash
  docker compose -f docker-compose.yml -f docker-compose.local-tools.yml up -d
  ```

- **Secretos criptográficos y TLS de SQL Server fuera del repo y de las bases:** las llaves y certificados se generan en una ruta ignorada por Git y `.dockerignore` (`./shared/keys/` por defecto o un directorio externo fuera del repositorio) y se montan con Docker Compose `secrets:` bajo `/run/secrets/<nombre>` (y la CA pública de SQL Server como volumen `:ro` en `/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt`):

  | Secreto / archivo Compose | Variable de entorno | Ruta montada | Servicios autorizados |
  |---|---|---|---|
  | `jwt_public_key` | `JWT_PUBLIC_KEY_PATH` | `/run/secrets/jwt_public_key` | Todos los microservicios y workers (heredado por `*django-service-base`, `*django-worker-base` y `*django-env-base`) |
  | `jwt_private_key` | `JWT_PRIVATE_KEY_PATH` | `/run/secrets/jwt_private_key` | Solo `ms-auth` |
  | `fernet_key` | `FERNET_KEY_PATH` | `/run/secrets/fernet_key` | `ms-auth` (secreto TOTP) y servicios que cifran documentos o evidencias (`ms-identidades`, `ms-estudiantes`, `ms-cuidadores`, `ms-retiros`). `ms-retiros-worker`, `ms-retiros-retencion` y `ms-retiros-avisos` no la montan: no descifran |
  | `hmac_autorizaciones_key` | `HMAC_AUTORIZACIONES_KEY_PATH` | `/run/secrets/hmac_autorizaciones_key` | Solo `ms-cuidadores` y su worker `ms-cuidadores-retencion`, que comprueba y actualiza la firma de los temporales que vence. El worker no recibe `fernet_key`: no descifra fotos |
  | `hmac_pases_key` | `HMAC_PASES_KEY_PATH` | `/run/secrets/hmac_pases_key` | `ms-retiros` y `ms-retiros-worker` (firman los pases QR). `ms-retiros-retencion` la monta solo porque el proceso no arranca sin ella; no firma. `ms-retiros-avisos` no la monta: no firma |
  | `sqlserver_tls_cert` / `sqlserver_tls_key` | `SQLSERVER_TLS_CERT_FILE` / `SQLSERVER_TLS_KEY_FILE` | `/run/secrets/sqlserver_tls_*` | Solo `sqlserver` (configurados vía `sql-init/mssql.conf`) |
  | `sqlserver_ca.pem` (CA pública) | `SQLSERVER_CA_CERT_FILE` | `/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt` | Todos los microservicios, workers y `ms-auditoria-migrate` (heredado por `*django-service-base` y `*django-worker-base`; instalado por `shared/docker-entrypoint.sh`) |

  > Importante: en YAML de Docker Compose, redefinir la lista `secrets:`, `volumes:`, el mapa `environment:` o el mapa `depends_on:` en un servicio que hereda `<<: *django-service-base` **reemplaza** la clave heredada. Por ello, todo servicio que añada `fernet_key`, `hmac_autorizaciones_key`, `hmac_pases_key` o `jwt_private_key` debe incluir también `jwt_public_key` en su lista `secrets:`; todo servicio que defina `volumes:` debe conservar el montaje `:ro` de `SQLSERVER_CA_CERT_FILE`; todo servicio que defina `environment:` debe incluir `<<: *django-env-base` para heredar `JWT_PUBLIC_KEY_PATH`, `REDIS_URL`, `RABBITMQ_URL` y las variables TLS de SQL Server; y todo servicio que necesite los buckets de almacenamiento de objetos (`ms-estudiantes`, `ms-cuidadores`, `ms-retiros`) debe incluir `sql-init`, `redis`, `rabbitmq` y `minio-init` (`condition: service_completed_successfully`) en `depends_on:`.

- **Almacenamiento de objetos S3 compatible (`minio` / `minio-init`):** ambos servicios usan la imagen fijada de `pgsty/silo` (fork comunitario mantenido de MinIO, compatible con S3, `MINIO_*`, consola web en `:9001` y cliente `mc`), dado que MinIO retiró `minio/minio` y `minio/mc` de Docker Hub.

## Puesta en marcha de la infraestructura base

1. Copiar `.env.example` a `.env` en la raíz del repositorio y reemplazar todas las contraseñas por valores locales únicos que cumplan la política de complejidad de SQL Server (al menos 8 caracteres combinando mayúsculas, minúsculas, dígitos y símbolos). Evitar `@ : / # ? %` en `REDIS_PASSWORD`, `RABBITMQ_DEFAULT_PASS` y `MINIO_ROOT_PASSWORD` para no romper URIs:

   ```bash
   cp .env.example .env
   ```

2. Generar las llaves locales (JWT RS256, Fernet, HMAC >= 32 bytes y certificados TLS de SQL Server) sin imprimir su contenido:

   ```bash
   python scripts/generar_secretos_locales.py
   ```

   Si ya tienes llaves y se agregó una nueva (por ejemplo `hmac_pases.key` o el conjunto TLS de SQL Server), usa `--faltantes`: crea solo las que no existen. `--force` las cambia todas y deja ilegible lo ya cifrado.

   Para guardarlas fuera del directorio del repositorio, pasa `--dir /ruta/externa/secretos` y actualiza las variables `*_KEY_FILE` / `SQLSERVER_*_FILE` en `.env`.

3. Levantar el stack base (`sqlserver`, `sql-init`, `redis`, `rabbitmq`, `minio`, `minio-init`, `gateway`):

   ```bash
   docker compose up -d
   ```

4. Re-ejecutar manualmente la inicialización (por ejemplo, tras rotar una contraseña `DB_*_PASSWORD` en `.env`):

   ```bash
   docker compose run --rm sql-init
   ```

## Patrón para registrar cada microservicio y sus workers en `docker-compose.yml`

Cuando el código del microservicio ya exista en `main`, cada responsable agrega su servicio a `docker-compose.yml` reutilizando los anchors base (`*django-service-base`, `*django-env-base`, `*django-healthcheck` y `*django-worker-base`).

> Nota: estos fragmentos son una base común y **no sustituyen** las variables específicas de cada servicio; revisa siempre `services/<servicio>/.env.example`. `JWT_PUBLIC_KEY_PATH`, `REDIS_URL` y `RABBITMQ_URL` se heredan vía `<<: *django-env-base`; variables adicionales como `FERNET_KEY_PATH` aplican solo a `ms-auth`, `ms-identidades`, `ms-estudiantes`, `ms-cuidadores` y `ms-retiros`, `HMAC_AUTORIZACIONES_KEY_PATH` solo a `ms-cuidadores` y `HMAC_PASES_KEY_PATH` solo a `ms-retiros` (junto con `MINIO_*`, `MS_AUTH_URL` o `INTERNAL_SERVICE_TOKEN` cuando corresponda).

### Servicio HTTP estándar (Django + `/health`)

El comando de servidor HTTP y la ejecución de migraciones se definen en el `Dockerfile` o en el issue propio de cada microservicio:

```yaml
  ms-instituciones:
    <<: *django-service-base
    build:
      context: .
      dockerfile: services/ms-instituciones/Dockerfile
    environment:
      <<: *django-env-base
      SERVICE_NAME: ms-instituciones
      DJANGO_SECRET_KEY: ${MS_INSTITUCIONES_SECRET_KEY:?Set MS_INSTITUCIONES_SECRET_KEY in .env}
      DB_HOST: sqlserver
      DB_PORT: "1433"
      DB_NAME: db_instituciones
      DB_USER: usr_instituciones
      DB_PASSWORD: ${DB_INSTITUCIONES_PASSWORD:?Set DB_INSTITUCIONES_PASSWORD in .env}
```

Si un servicio además necesita `fernet_key` o `hmac_autorizaciones_key`, declara la lista completa incluyendo `jwt_public_key`:

```yaml
    secrets:
      - jwt_public_key
      - fernet_key
      - hmac_autorizaciones_key
```

> Todos los servicios HTTP deben exponer `GET /health` en el puerto `8000` (el anchor `*django-service-base` ya incluye el `healthcheck` contra `http://localhost:8000/health`).

### Servicio ASGI / WebSockets (`daphne` en `ms-notificaciones` y `ms-chat`)

```yaml
  ms-notificaciones:
    <<: *django-service-base
    build:
      context: .
      dockerfile: services/ms-notificaciones/Dockerfile
    command: >
      sh -c "python manage.py migrate --noinput &&
             daphne -b 0.0.0.0 -p 8000 config.asgi:application"
    environment:
      <<: *django-env-base
      SERVICE_NAME: ms-notificaciones
      DJANGO_SECRET_KEY: ${MS_NOTIFICACIONES_SECRET_KEY:?Set MS_NOTIFICACIONES_SECRET_KEY in .env}
      DB_HOST: sqlserver
      DB_PORT: "1433"
      DB_NAME: db_notificaciones
      DB_USER: usr_notificaciones
      DB_PASSWORD: ${DB_NOTIFICACIONES_PASSWORD:?Set DB_NOTIFICACIONES_PASSWORD in .env}
```

### Workers de RabbitMQ (`consumir_auditoria`, `consumir_notificaciones`, `consumir_alertas`, `consumir_revocaciones`)

Los workers de consola usan `*django-worker-base` (sin healthcheck HTTP) y dependen del mismo servicio de imagen que su microservicio:

```yaml
  ms-auditoria-worker:
    <<: *django-worker-base
    build:
      context: .
      dockerfile: services/ms-auditoria/Dockerfile
    command: ["python", "manage.py", "consumir_auditoria"]
    environment:
      <<: *django-env-base
      SERVICE_NAME: ms-auditoria
      DJANGO_SECRET_KEY: ${MS_AUDITORIA_SECRET_KEY:?Set MS_AUDITORIA_SECRET_KEY in .env}
      DB_HOST: sqlserver
      DB_PORT: "1433"
      DB_NAME: db_auditoria
      DB_USER: usr_auditoria
      DB_PASSWORD: ${DB_AUDITORIA_PASSWORD:?Set DB_AUDITORIA_PASSWORD in .env}
```

De igual manera se registran `ms-notificaciones-worker` (`python manage.py consumir_notificaciones`) y `ms-alertas-worker` (`python manage.py consumir_alertas`) sobre `services/ms-notificaciones/Dockerfile` y `db_notificaciones`.

`ms-auth-worker` (`python manage.py consumir_revocaciones`) usa `services/ms-auth/Dockerfile` y `db_auth`. No recibe la llave privada, la Fernet ni el token interno: en su lugar lleva valores que no sirven, porque `settings.py` los exige para arrancar.

`ms-auth-avisos` (`python manage.py enviar_avisos`) usa el mismo Dockerfile y la misma base. No consume colas: reenvía a `retiros.revocaciones` el aviso `cuenta.bloqueada` que no salió al bloquear. Espera a que `ms-auth` esté sano, porque sus migraciones crean la tabla de avisos. Tampoco recibe la llave privada, la Fernet ni el token interno.

`ms-identidades-worker` (`python manage.py enviar_avisos`) usa `services/ms-identidades/Dockerfile` y `db_identidades`. No consume colas: reenvía a `auth.revocaciones` y `retiros.revocaciones` los avisos `membresia.desactivada` que no salieron al dar la baja. Espera a que `ms-identidades` esté sano, porque sus migraciones crean la tabla de avisos. No recibe el token interno, y sí las variables `DB_ENCRYPT`, `DB_TRUST_SERVER_CERTIFICATE` y `DB_SERVER_CERTIFICATE`.

`ms-cuidadores-worker` (`python manage.py enviar_avisos`) usa `services/ms-cuidadores/Dockerfile` y `db_cuidadores`. Hace lo mismo con los avisos `autorizacion.revocada` que no salieron al revocar: los reenvía a `retiros.revocaciones`. Espera a que `ms-cuidadores` esté sano, porque sus migraciones crean la tabla de avisos. Solo recibe `jwt_public_key`: no firma, no cifra ni llama a otros servicios, así que `FERNET_KEY_PATH` y `HMAC_AUTORIZACIONES_KEY_PATH` apuntan a ese archivo, que no sirve para eso, y no recibe el token interno.

`ms-retiros-worker` (`python manage.py consumir_revocaciones`) usa `services/ms-retiros/Dockerfile` y `db_retiros`. Lee `retiros.revocaciones` y anula pases. Recibe `hmac_pases_key`, porque anular un pase es comprobar su firma y volver a firmarlo; no recibe el token interno. Espera a que `ms-retiros` esté sano, porque sus migraciones crean las columnas que consulta.

`ms-retiros-avisos` (`python manage.py enviar_avisos`) usa el mismo Dockerfile y la misma base. No consume colas: reenvía a `audit.events` y `notificaciones.eventos` los avisos `pase.emitido` y `retiro.confirmado` que no salieron al guardarlos. No firma ni descifra, así que no monta `hmac_pases_key` ni `fernet_key`. Espera a que `ms-retiros` esté sano, porque sus migraciones crean la tabla de avisos.

## Pruebas locales de validación

Las pruebas automatizadas verifican el script SQL, el wrapper POSIX `run-init.sh` (escape de comillas, ausencia de secretos en `argv`/logs y modo fail-closed), `.env.example`, la generación de llaves locales y la configuración de `docker compose`:

```bash
python -m pytest -v sql-init/tests/test_sql_init_and_compose.py
```
