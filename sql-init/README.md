# Inicialización de bases de datos (`sql-init`) y Compose base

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
| `ms-auditoria` | `db_auditoria` | `usr_auditoria` | `DB_AUDITORIA_PASSWORD` |

Cada login:
- Tiene `DEFAULT_DATABASE` apuntando únicamente a su propia base.
- Tiene usuario confinado (`db_owner`) exclusivamente en su base lógica, sin roles a nivel de servidor.
- Bloquea conexiones por `guest` en la base (`REVOKE CONNECT FROM [guest]`).

## Puesta en marcha de la infraestructura base

1. Copiar `.env.example` a `.env` en la raíz del repositorio y reemplazar todas las contraseñas por valores locales únicos que cumplan la política de complejidad de SQL Server (al menos 8 caracteres combinando mayúsculas, minúsculas, dígitos y símbolos):

   ```bash
   cp .env.example .env
   ```

2. Levantar el stack base (`sqlserver`, `sql-init`, `redis`, `rabbitmq`, `minio`, `gateway`):

   ```bash
   docker compose up -d
   ```

3. Re-ejecutar manualmente la inicialización (por ejemplo, tras rotar una contraseña `DB_*_PASSWORD` en `.env`):

   ```bash
   docker compose run --rm sql-init
   ```

## Patrón para registrar cada microservicio y sus workers en `docker-compose.yml`

Cuando el código del microservicio ya exista en `main`, cada responsable agrega su servicio a `docker-compose.yml` reutilizando los anchors base (`*django-service-base`, `*django-healthcheck` y `*django-worker-base`).

### Servicio HTTP estándar (Django + `/health`)

```yaml
  ms-instituciones:
    <<: *django-service-base
    build:
      context: .
      dockerfile: services/ms-instituciones/Dockerfile
    command: >
      sh -c "python manage.py migrate --noinput &&
             gunicorn config.wsgi:application --bind 0.0.0.0:8000"
    environment:
      SERVICE_NAME: ms-instituciones
      DB_HOST: sqlserver
      DB_PORT: "1433"
      DB_NAME: db_instituciones
      DB_USER: usr_instituciones
      DB_PASSWORD: ${DB_INSTITUCIONES_PASSWORD:?Set DB_INSTITUCIONES_PASSWORD in .env}
      REDIS_URL: redis://redis:6379/0
      RABBITMQ_URL: amqp://${RABBITMQ_DEFAULT_USER}:${RABBITMQ_DEFAULT_PASS}@rabbitmq:5672/
```

> Nota: todos los servicios HTTP deben exponer `GET /health` en el puerto `8000` (el anchor `*django-service-base` ya incluye el `healthcheck` contra `http://localhost:8000/health`).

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
      SERVICE_NAME: ms-notificaciones
      DB_HOST: sqlserver
      DB_PORT: "1433"
      DB_NAME: db_notificaciones
      DB_USER: usr_notificaciones
      DB_PASSWORD: ${DB_NOTIFICACIONES_PASSWORD:?Set DB_NOTIFICACIONES_PASSWORD in .env}
      REDIS_URL: redis://redis:6379/0
      RABBITMQ_URL: amqp://${RABBITMQ_DEFAULT_USER}:${RABBITMQ_DEFAULT_PASS}@rabbitmq:5672/
```

### Workers de RabbitMQ (`consumir_auditoria`, `consumir_notificaciones`, `consumir_alertas`)

Los workers de consola usan `*django-worker-base` (sin healthcheck HTTP) y dependen del mismo servicio de imagen que su microservicio:

```yaml
  ms-auditoria-worker:
    <<: *django-worker-base
    build:
      context: .
      dockerfile: services/ms-auditoria/Dockerfile
    command: ["python", "manage.py", "consumir_auditoria"]
    environment:
      SERVICE_NAME: ms-auditoria
      DB_HOST: sqlserver
      DB_PORT: "1433"
      DB_NAME: db_auditoria
      DB_USER: usr_auditoria
      DB_PASSWORD: ${DB_AUDITORIA_PASSWORD:?Set DB_AUDITORIA_PASSWORD in .env}
      REDIS_URL: redis://redis:6379/0
      RABBITMQ_URL: amqp://${RABBITMQ_DEFAULT_USER}:${RABBITMQ_DEFAULT_PASS}@rabbitmq:5672/
```

De igual manera se registran `ms-notificaciones-worker` (`python manage.py consumir_notificaciones`) y `ms-alertas-worker` (`python manage.py consumir_alertas`) sobre `services/ms-notificaciones/Dockerfile` y `db_notificaciones`.

## Pruebas locales de validación

Las pruebas automatizadas verifican el script SQL, el wrapper POSIX `run-init.sh` (escape de comillas, ausencia de secretos en `argv`/logs y modo fail-closed), `.env.example` y la configuración de `docker compose`:

```bash
python -m pytest -v sql-init/tests/test_sql_init_and_compose.py
```
