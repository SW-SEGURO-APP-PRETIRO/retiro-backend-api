# ms-cuidadores

Cuidadores fijos y temporales. Base propia: `db_cuidadores`, con tres tablas.

- `Cuidador`: persona que retira. No guarda correo ni teléfono.
- `AutorizacionCuidador`: permiso de un cuidador para un estudiante, con su estado y su firma.
- `PersonaBloqueada`: quién no puede retirar a un estudiante. Sus reglas llegan con BE-2.6.

## Registro (`cuidadores/services.py`)

- Solo un `PADRE` con `step_up: true` registra cuidadores. El plantel sale del JWT.
- **Fijo:** una fila por persona y plantel. Si otro padre ya la registró, se reutiliza sin cambiar
  sus datos. `perfil_id` queda vacío hasta que el colegio lo aprueba.
- **Temporal:** una fila por registro, sin cuenta ni perfil.
- **Titular** (`es_titular`): el propio padre. Usa su perfil, no crea otra cuenta y no guarda foto.

## Autorizaciones (`cuidadores/autorizaciones.py`)

| Operación | Quién | Estado que deja |
|---|---|---|
| Solicitar un fijo | `PADRE` vinculado al estudiante | `PENDIENTE` |
| Crear un temporal, de 1 a 7 días | `PADRE` vinculado al estudiante | `APROBADA` |
| Aprobar o rechazar un fijo | `ADMIN_ESCOLAR` | `APROBADA` o `RECHAZADA` |
| Revocar una vigente | `PADRE` o `ADMIN_ESCOLAR` | `REVOCADA` |
| Autorizar al propio padre | El sistema, al vincularlo | `APROBADA` |

- Las operaciones de personas exigen `step_up: true`.
- **Cupo:** 5 autorizaciones aprobadas y sin vencer por estudiante. No cuentan las pendientes ni la
  del propio padre. Las operaciones de un mismo estudiante pasan de una en una.
- **Vencimiento:** el temporal sigue `APROBADA`, pero deja de contar al terminar su último día.
- **Firma (`cuidadores/firma.py`):** HMAC-SHA256 con la clave de `HMAC_AUTORIZACIONES_KEY_PATH`, de al
  menos 32 bytes. Si la fila se cambió fuera del servicio, la operación se deniega.

## Endpoints

Contrato: [`contracts/openapi-ms-cuidadores.yaml`](../../contracts/openapi-ms-cuidadores.yaml).

| Método y ruta | Quién |
|---|---|
| `GET /api/v1/cuidadores/autorizaciones/` | `ADMIN_ESCOLAR`: las de su plantel. `PADRE`: las que solicitó y su propio pase. `CUIDADOR_FIJO`: las suyas aprobadas o revocadas. |
| `GET /api/v1/cuidadores/autorizaciones/<id>/` | Los mismos. Incluye la cédula del cuidador. |
| `POST /api/v1/cuidadores/autorizaciones/<id>/rechazar/` | `ADMIN_ESCOLAR` + `step_up` |
| `POST /api/v1/cuidadores/autorizaciones/<id>/revocar/` | `ADMIN_ESCOLAR`, o el `PADRE` que la solicitó, + `step_up` |

El listado admite los filtros `estado`, `tipo` y `estudiante_id`; 20 por página, máximo 100.

## Foto del documento (`cuidadores/fotos.py`)

Solo PNG: se comprueban la extensión, el tipo MIME y la cabecera. Máximo 5 MB y 20 megapíxeles,
mínimo 200 px por lado. Se vuelve a codificar sin metadatos y se cifra con Fernet. La llave se lee
de `FERNET_KEY_PATH`.

## Pendiente

- Endpoints para solicitar un fijo, crear un temporal y aprobar: esperan a `ms-estudiantes` y `ms-auth`.
- Publicar `autorizacion.revocada` (contrato de eventos, #41).
- Consultar el vínculo del padre a `ms-estudiantes`. `autorizaciones.py` ya recibe esa consulta como parámetro.
- Al aprobar un fijo: crear cuenta y perfil, y enviar la clave temporal (`ms-auth`, `ms-identidades`, SMTP).
- Guardar las fotos en MinIO (BE-5.2). `services.py` ya recibe el almacén como parámetro.
- Registrar el servicio en `docker-compose.yml` y en el gateway.

## Pruebas

Usan SQLite en memoria, sin servicios externos ni llaves reales. Desde esta carpeta:

```bash
pip install -r requirements.txt
pytest
```

Para regenerar el contrato después de cambiar un endpoint:

```bash
PYTHONPATH=../.. python manage.py spectacular --settings=tests.settings \
  --file ../../contracts/openapi-ms-cuidadores.yaml --validate --fail-on-warn
```
