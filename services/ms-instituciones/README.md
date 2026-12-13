# ms-instituciones

Microservicio de gestión institucional, cursos y puertas físicas (issues `#8`, `#16` BE-1.5, `#17` BE-1.6 y `#22` BE-1.11). Base de datos propia y aislada: `db_instituciones` (usuario `usr_instituciones`).

## Tablas de dominio (propiedad exclusiva)

- `Institucion`: entidad educativa raíz (*tenant*), con estado (`PENDIENTE`, `ACTIVA`, `SUSPENDIDA`, `RECHAZADA`), `motivo_estado`, `zona_horaria` (default `America/Guayaquil`), `retencion_foto_entrega_dias` (30–365, default `90`), `holgura_minutos` (15–45, default `30`), `creada_por_id`, `resuelta_por_id` y `resuelta_en`. No existe `TokenVerificacion`.
- `Curso`: cursos de la institución con `hora_salida` y estado `activo` (sin grado, paralelo ni matrícula).
- `Puerta`: puntos físicos de acceso y retiro por institución (`activa`).

## Endpoints REST y permisos RBAC

Contrato OpenAPI publicado en [`contracts/openapi-ms-instituciones.yaml`](../../contracts/openapi-ms-instituciones.yaml).

- `GET /health` — público; verifica conexión a BD.
- `POST /api/v1/instituciones/` — público (`AllowAny`); registra postulación en estado `PENDIENTE` (sin verificación previa de correo). Valida RUC, cédula y contraseña inicial `FIA_SOS.1` sin almacenar ni devolver contraseñas.
- `GET /api/v1/instituciones/` — `ADMIN_SISTEMA`; listado filtrable por `?estado=`.
- `GET /api/v1/instituciones/pendientes/` — `ADMIN_SISTEMA`; bandeja de pendientes exponiendo `creada_por_id`, `resuelta_por_id`, `resuelta_en` y `motivo_estado`.
- `GET /api/v1/instituciones/<id>/` — `ADMIN_SISTEMA` o miembro autenticado de esa misma institución (`403` cruzado).
- `POST /api/v1/instituciones/<id>/aprobar/` — `ADMIN_SISTEMA` + `step_up=true` (`403` si falta).
- `POST /api/v1/instituciones/<id>/rechazar/` — `ADMIN_SISTEMA` + `step_up=true`, exige `motivo` obligatorio.
- `POST /api/v1/instituciones/<id>/suspender/` — `ADMIN_SISTEMA` + `step_up=true`, exige `motivo` obligatorio.
- `POST /api/v1/instituciones/<id>/reactivar/` — `ADMIN_SISTEMA` + `step_up=true`.
- `GET /api/v1/instituciones/mi-institucion/` — miembros escolares (`403` a `ADMIN_SISTEMA`).
- `PATCH /api/v1/instituciones/mi-institucion/` — solo `ADMIN_ESCOLAR` sobre su `institucion_id` del JWT (ignora `institucion_id`, `rol`, `usuario_id` y `estado` en el body):
  - `nombre`, `ruc`, `direccion`, `telefono`, `responsable` y `zona_horaria`: sin `step_up`.
  - `retencion_foto_entrega_dias` (30–365) y `holgura_minutos` (15–45): **exigen `step_up=true`** (`403` si falta).
- `GET/POST /api/v1/instituciones/cursos/` y `GET/PATCH/DELETE /api/v1/instituciones/cursos/<id>/` — lectura para miembros del plantel (`403` a `ADMIN_SISTEMA`); escritura exclusiva de `ADMIN_ESCOLAR` dentro de su `institucion_id`.
- `GET/POST /api/v1/instituciones/puertas/` y `GET/PATCH/DELETE /api/v1/instituciones/puertas/<id>/` — mismas reglas que cursos.

### Coordinación desacoplada con `ms-auth` / `ms-identidades`

Mientras `ms-auth` (`#6`) y `ms-identidades` (`#9`) no publiquen contrato HTTP definitivo, `instituciones/services.py` define el puerto `ProvisionadorCuentaPort` (`NoOpProvisionadorCuenta` por defecto) para enlazar el alta/activación del administrador postulado sin inventar rutas HTTP no contratadas.

## Eventos RabbitMQ publicados (`audit.events`)

Usa `shared/event_bus.py` hacia la cola `audit.events` con degradación segura en log si RabbitMQ no está disponible localmente.

- **Sobre estándar:**
  - `version`: `"1.0"`
  - `event_id`: UUID v4 único para deduplicación/idempotencia en consumidores
  - `institucion_id`: entero de la institución
  - `categoria`: `"TECNICA"` (ciclo de vida `institucion.estado`) u `"OPERATIVA"` (ficha, cursos y puertas)
  - `tipo`: `institucion.estado`, `institucion.actualizada`, `curso.creado`, `curso.actualizado`, `curso.eliminado`, `puerta.creada`, `puerta.actualizada`, `puerta.eliminada`
  - `actor_id`, `ip_origen`, `resultado` (`"EXITO"`), `detalle` (incluye `version`, `event_id` y metadatos sin secretos ni contraseñas).

## Ejecución local, OpenAPI y pruebas

```bash
# Desde la raíz del repositorio
export PYTHONPATH="$(pwd)"

# Validar configuración, migraciones y esquema OpenAPI
.venv/bin/python services/ms-instituciones/manage.py check --settings=tests.settings
.venv/bin/python services/ms-instituciones/manage.py makemigrations --check --dry-run --settings=tests.settings
.venv/bin/python services/ms-instituciones/manage.py spectacular --settings=tests.settings --file contracts/openapi-ms-instituciones.yaml --validate --fail-on-warn

# Ejecutar suite de pruebas aislada (SQLite en memoria + llaves RSA efímeras)
.venv/bin/pytest services/ms-instituciones
```

## Código heredado en `src/` que queda obsoleto

Al completarse la integración de este servicio y de su entrada en el Gateway (`BE-5.3` / cierre de `#8`), todo el paquete monolítico heredado en `src/apps/instituciones/` queda reemplazado y debe eliminarse (`BE-5.5`):

- `src/apps/instituciones/models.py` (`Institucion`, `Curso`, `Puerta` y la eliminada `TokenVerificacion`)
- `src/apps/instituciones/serializers.py`
- `src/apps/instituciones/services.py`
- `src/apps/instituciones/views.py`
- `src/apps/instituciones/urls.py`
- `src/apps/instituciones/migrations/`
