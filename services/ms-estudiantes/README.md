# ms-estudiantes

Microservicio de padrón estudiantil, vínculos legales padre-estudiante y resguardo cifrado de fotografías de documento (issues `#8`, `#24` BE-2.1, `#25` BE-2.2, `#26` BE-2.3 y `#30` BE-2.7). Base de datos propia y aislada: `db_estudiantes` (usuario `usr_estudiantes`).

## Tablas de dominio (propiedad exclusiva)

- `Estudiante`: alumnos por `institucion_id`, con `cedula`, `nombres`, `apellidos`, `fecha_nacimiento`, `curso_id` (referencia externa por ID), `hora_salida_especial`, `foto_key` y `estado` (`ACTIVO` / `INACTIVO`). No existen `parentesco` ni código de matrícula, ni claves foráneas hacia otras bases.
- `RelacionPadreEstudiante`: vínculo legal (`institucion_id`, `padre_perfil_id`, `estudiante_id`, `vigente`). Unicidad por `(padre_perfil_id, estudiante_id)`.

## Endpoints REST y permisos RBAC

Contrato OpenAPI publicado en [`contracts/openapi-ms-estudiantes.yaml`](../../contracts/openapi-ms-estudiantes.yaml).

> **Seguridad multi-tenant:** `ADMIN_SISTEMA`, `GUARDIA` y `CUIDADOR_FIJO` reciben `403 Forbidden` en todos los endpoints de este servicio. El `institucion_id` y el `perfil_id` se obtienen exclusivamente de los claims del JWT RS256 verificado (`shared/drf_jwt.py`), ignorando cualquier `institucion_id`, `rol`, `usuario_id` o `foto_key` enviado en el body. Todas las rutas verifican que la institución esté `ACTIVA` consultando siempre primero `instituciones_suspendidas` en Redis (bloqueo `403` inmediato) y, si Redis está disponible, usando una caché en memoria de TTL corto (`INSTITUCION_ACTIVA_CACHE_TTL_SECONDS`, default `30` s) solo para estado `ACTIVA`; si Redis falla o no hay caché vigente, se consulta `ms-instituciones` en vivo con pool HTTP reutilizable (`503` fail-closed si no responde).

- `GET /health` — público; verifica conexión a BD.
- `GET /api/v1/estudiantes/` — `ADMIN_ESCOLAR` lista/filtra (`?q=`, `?estado=`, `?curso_id=`) en su institución; `PADRE` lista únicamente estudiantes con `RelacionPadreEstudiante(vigente=True)` para su `perfil_id`. Respuesta **siempre paginada** (`ESTUDIANTES_PAGE_SIZE=20`, `ESTUDIANTES_MAX_PAGE_SIZE=100` en `settings`).
- `POST /api/v1/estudiantes/` — `ADMIN_ESCOLAR`; alta de estudiante validando contra `ms-instituciones` que `curso_id` exista, pertenezca al plantel y tenga `activo=true` (`400` si no cumple).
- `GET /api/v1/estudiantes/sin-representante/` — `ADMIN_ESCOLAR`; lista paginada de estudiantes `ACTIVO` sin ningún vínculo vigente.
- `GET /api/v1/estudiantes/<id>/` — `ADMIN_ESCOLAR` de esa institución o `PADRE` con vínculo vigente (`403` si el vínculo está revocado o pertenece a otro estudiante).
- `PATCH /api/v1/estudiantes/<id>/` — `ADMIN_ESCOLAR`; valida pertenencia y vigencia (`activo=true`) de `curso_id` si se modifica; pasar `estado` a `INACTIVO` **exige `step_up=true`** (`403` si falta), publica auditoría obligatoria, elimina el objeto cifrado de MinIO/S3 y limpia `foto_key = null`.
- `PUT /api/v1/estudiantes/<id>/foto-documento/` — `ADMIN_ESCOLAR` (`multipart/form-data`, campo `foto` con `format: binary` en OpenAPI); el parser multipart acotado (`LimitedMultiPartParser`) y la vista rechazan con `413` antes de cargar más de 5 MB en memoria (`400` si es `0` bytes), valida cabecera mágica, decodificación real, dimensiones, elimina metadatos EXIF/ICC/XMP y cifra con Fernet antes de guardar en MinIO/S3. Al reemplazar, reintenta borrar la clave anterior y si falla registra error con la clave huérfana y revierte con `503`.
- `GET /api/v1/estudiantes/<id>/foto-documento/` — `ADMIN_ESCOLAR` del plantel o `PADRE` con vínculo vigente; descifra en memoria y responde con `Cache-Control: no-store, no-cache, must-revalidate, private`.
- `DELETE /api/v1/estudiantes/<id>/foto-documento/` — `ADMIN_ESCOLAR` + `step_up=true`.
- `GET/POST /api/v1/estudiantes/relaciones-padre-estudiante/` — consulta (`ADMIN_ESCOLAR` o `PADRE` sobre sus vínculos vigentes) y alta/reactivación (`ADMIN_ESCOLAR`). El alta valida `padre_perfil_id` contra `ms-identidades` fail-closed (`400` si no existe o no es `PADRE` activo de la institución, `503` si `MS_IDENTIDADES_URL` no está configurado/no responde), usa `select_for_update()` + captura `IntegrityError` (`409 Conflict`), y al dejar el vínculo vigente invoca `POST /api/v1/cuidadores/internos/titulares/` en `ms-cuidadores` (`X-Internal-Service-Token`, cuerpo `{institucion_id, estudiante_id, perfil_id}`) para crear la autorización `es_titular` del padre (rollback con `409` si está bloqueado/no activo o `503` si `ms-cuidadores` no responde o no está configurado).
- `GET/DELETE /api/v1/estudiantes/relaciones-padre-estudiante/<id>/` y `POST /api/v1/estudiantes/relaciones-padre-estudiante/<id>/revocar/` — revocar (`vigente=False`) es exclusivo de `ADMIN_ESCOLAR` y **exige `step_up=true`** (`403` si falta).

## Validador único de fotografías y cifrado Fernet (`shared/fotos_documento.py`)

Implementado en `shared/fotos_documento.py` (re-exportado por `estudiantes/fotos.py`) para reutilización directa desde `ms-identidades` (foto de documento del padre, `BE-1.8`) y `ms-cuidadores` (`BE-2.4` mediante `solo_png=True`). La configuración base con TLS estricto para SQL Server (`Encrypt=yes;TrustServerCertificate=no` por defecto) vive en `shared/django_settings.py` y la auditoría en `shared/event_bus.py`.

- Rechaza archivo vacío (`0` bytes) y archivos mayores a `5.242.880` bytes (5 MB) antes de leer el cuerpo (`413` en el parser HTTP).
- Inspecciona la cabecera mágica real (PNG `\x89PNG\r\n\x1a\n` o JPEG `\xff\xd8\xff`; con `solo_png=True` rechaza JPEG).
- Decodifica realmente con Pillow, exige mínimo `200x200` px y máximo `20.000.000` píxeles (20 MP).
- Recodifica desde píxeles puros eliminando todo metadato EXIF/GPS/XMP/ICC.
- Cifra con **Fernet** (`FERNET_KEY` / `FERNET_KEY_PATH` fuera de la BD y del repositorio) antes de escribir en MinIO/S3.

## Eventos RabbitMQ publicados (`audit.events`)

Publica en la cola `audit.events` con `version: "1.0"` y `event_id` UUID4 para idempotencia. Las operaciones con `step_up` (`estudiante.inactivado`, `estudiante.foto_eliminada`, `relacion_padre_estudiante.revocada`) exigen publicación obligatoria (`503` y rollback si RabbitMQ falla); el resto degrada en log si RabbitMQ no responde en local:
- `estudiante.creado`, `estudiante.actualizado`, `estudiante.inactivado`, `estudiante.foto_actualizada`, `estudiante.foto_eliminada`, `relacion_padre_estudiante.creada`, `relacion_padre_estudiante.revocada` (`categoria: "OPERATIVA"`).

## Ejecución local, OpenAPI y pruebas

```bash
# Desde la raíz del repositorio
export PYTHONPATH="$(pwd)"

# Validar configuración, migraciones y esquema OpenAPI
.venv/bin/python services/ms-estudiantes/manage.py check --settings=tests.settings
.venv/bin/python services/ms-estudiantes/manage.py makemigrations --check --dry-run --settings=tests.settings
.venv/bin/python services/ms-estudiantes/manage.py spectacular --settings=tests.settings --file contracts/openapi-ms-estudiantes.yaml --validate --fail-on-warn

# Ejecutar suite de pruebas aislada (SQLite en memoria, Storage en memoria y llaves efímeras)
.venv/bin/pytest services/ms-estudiantes
```

## Código heredado en `src/` que queda obsoleto

Al completarse la integración de este servicio y de `#6`/`#9` (`ms-auth` y `ms-identidades`, que comparten archivo en el monolito), quedan obsoletas las siguientes piezas de `src/apps/cuentas/` para su retiro en `BE-5.5`:

- Modelos `Estudiante` y `RelacionPadreEstudiante` en `src/apps/cuentas/models.py`
- Serializadores `EstudianteSerializer` y `RelacionPadreEstudianteSerializer` en `src/apps/cuentas/serializers.py`
- Servicios `crear_estudiante`, `editar_estudiante`, `crear_relacion`, `eliminar_estudiante`, `obtener_estudiante`, `nombres_estudiantes`, `padre_representa_estudiante` en `src/apps/cuentas/services.py`
- Vistas `PaginacionEstudiantes`, `filtrar_estudiantes`, `EstudianteListCreateView`, `EstudianteDetailView`, `RelacionListCreateView`, `RelacionDetailView` en `src/apps/cuentas/views.py`
- Rutas `estudiantes/` y `relaciones-padre-estudiante/` en `src/apps/cuentas/urls.py`
