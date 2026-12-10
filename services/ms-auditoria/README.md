# ms-auditoria

Microservicio de bitácora inmutable y no repudio (RS-19, RS-20, RS-21). Parte de la
arquitectura objetivo de nueve microservicios de `retiro-backend-api`. Base de datos propia: `db_auditoria`.

No expone endpoints de escritura: es un **consumidor** de eventos de RabbitMQ. Los demás
microservicios publican eventos con `shared/event_bus.py` → `publicar("audit.events", {...})`,
y este servicio los encadena con hash SHA-256 antes de guardarlos.

## Endpoints

- `GET /health` — sin autenticación, para checks de infraestructura.
- `GET /api/v1/auditoria/` — solo lectura, paginado. Requiere JWT con rol `ADMIN_SISTEMA`
  (ve todo) o `ADMIN_ESCOLAR` (filtrado por su `institucion_id`).

## Correr en local (sin Docker)

```bash
cp .env.example .env     # y ajustar DB_HOST/JWT_PUBLIC_KEY_PATH para tu máquina
export PYTHONPATH="<ruta a la raíz del repo>"   # necesario para que Python encuentre shared/
python manage.py migrate
python manage.py consumir_auditoria   # en una terminal aparte: escucha RabbitMQ
python manage.py runserver            # en otra terminal: sirve /health y /api/v1/auditoria/
```

## Pruebas

```bash
export PYTHONPATH="<ruta a la raíz del repo>"
python -m pytest
```

Corren contra SQLite en memoria (`tests/settings.py`), no necesitan SQL Server ni RabbitMQ
reales. Cubren la cadena de hash, los triggers de inmutabilidad y el aislamiento por institución.

## Pendiente (equipo, no individual)

Agregar este servicio a `docker-compose.yml` (raíz del repo) y su base/login en
`sql-init/init-databases.sql`, coordinando la integración con la configuración común de
infraestructura y los responsables de los servicios dependientes.
