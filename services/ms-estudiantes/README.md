# ms-estudiantes

Microservicio de padrón estudiantil, vínculos legales padre-estudiante y resguardo cifrado de fotografías de documento (issues `#8`, `#24` BE-2.1, `#25` BE-2.2, `#26` BE-2.3 y `#30` BE-2.7). Base de datos propia y aislada: `db_estudiantes` (usuario `usr_estudiantes`).

## Tablas de dominio (propiedad exclusiva)

- `Estudiante`: alumnos por `institucion_id`, con `cedula`, `nombres`, `apellidos`, `fecha_nacimiento`, `curso_id` (referencia externa por ID), `hora_salida_especial`, `foto_key` y `estado` (`ACTIVO` / `INACTIVO`). No existen `parentesco` ni código de matrícula, ni claves foráneas hacia otras bases.
- `RelacionPadreEstudiante`: vínculo legal (`institucion_id`, `padre_perfil_id`, `estudiante_id`, `vigente`). Unicidad por `(padre_perfil_id, estudiante_id)`.

## Endpoints REST y permisos RBAC

Contrato OpenAPI publicado en [`contracts/openapi-ms-estudiantes.yaml`](../../contracts/openapi-ms-estudiantes.yaml).

> **Seguridad multi-tenant:** `ADMIN_SISTEMA`, `GUARDIA` y `CUIDADOR_FIJO` reciben `403 Forbidden` en todos los endpoints de este servicio. El `institucion_id` y el `perfil_id` se obtienen exclusivamente de los claims del JWT RS256 verificado, ignorando cualquier `institucion_id`, `rol`, `usuario_id` o `foto_key` enviado en el body. Todas las rutas verifican que la institución esté `ACTIVA` (`instituciones_suspendidas` en Redis y `ms-instituciones`, fail-closed `503` si no responde).

- `GET /health` — público; verifica conexión a BD.
- `GET /api/v1/estudiantes/` — `ADMIN_ESCOLAR` lista/filtra (`?q=`, `?estado=`, `?curso_id=`, paginación opcional `?page=`) en su institución; `PADRE` lista únicamente estudiantes con `RelacionPadreEstudiante(vigente=True)` para su `perfil_id`.
- `POST /api/v1/estudiantes/` — `ADMIN_ESCOLAR`; alta de estudiante validando contra `ms-instituciones` que `curso_id` pertenezca al plantel (`400` si no pertenece).
- `GET /api/v1/estudiantes/sin-representante/` — `ADMIN_ESCOLAR`; lista estudiantes `ACTIVO` sin ningún vínculo vigente.
- `GET /api/v1/estudiantes/<id>/` — `ADMIN_ESCOLAR` de esa institución o `PADRE` con vínculo vigente (`403` si el vínculo está revocado o pertenece a otro estudiante).
- `PATCH /api/v1/estudiantes/<id>/` — `ADMIN_ESCOLAR`; valida pertenencia de `curso_id` si se modifica; pasar `estado` a `INACTIVO` **exige `step_up=true`** (`403` si falta), publica auditoría obligatoria, elimina el objeto cifrado de MinIO/S3 y limpia `foto_key = null`.
- `PUT /api/v1/estudiantes/<id>/foto-documento/` — `ADMIN_ESCOLAR` (`multipart/form-data`, campo `foto`); el parser multipart acotado (`LimitedMultiPartParser`) y la vista rechazan con `413` antes de cargar más de 5 MB en memoria (`400` si es `0` bytes), valida cabecera mágica, decodificación real, dimensiones, elimina metadatos EXIF/ICC/XMP y cifra con Fernet antes de guardar en MinIO/S3. Al reemplazar, reintenta borrar la clave anterior y si falla registra error con la clave huérfana y revierte con `503`.
- `GET /api/v1/estudiantes/<id>/foto-documento/` — `ADMIN_ESCOLAR` del plantel o `PADRE` con vínculo vigente; descifra en memoria y responde con `Cache-Control: no-store, no-cache, must-revalidate, private`.
- `DELETE /api/v1/estudiantes/<id>/foto-documento/` — `ADMIN_ESCOLAR` + `step_up=true`.
- `GET/POST /api/v1/estudiantes/relaciones-padre-estudiante/` — consulta (`ADMIN_ESCOLAR` o `PADRE` sobre sus vínculos vigentes) y alta/reactivación (`ADMIN_ESCOLAR`).
- `GET/DELETE /api/v1/estudiantes/relaciones-padre-estudiante/<id>/` y `POST /api/v1/estudiantes/relaciones-padre-estudiante/<id>/revocar/` — revocar (`vigente=False`) es exclusivo de `ADMIN_ESCOLAR` y **exige `step_up=true`** (`403` si falta).

## Validador único de fotografías y cifrado Fernet (`estudiantes/fotos.py`)

Implementado para reutilización directa (incluso desde `BE-2.4` mediante `solo_png=True`):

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
