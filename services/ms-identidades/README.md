# ms-identidades

Perfiles civiles y roles por plantel. Base propia: `db_identidades`, con dos tablas.

- `PerfilPersona`: datos civiles de cada usuario con cuenta. La cédula es obligatoria y única.
- `MembresiaInstitucion`: rol de una cuenta en un plantel. `GUARDIA` lleva además puerta, hora de
  inicio, hora de fin y días, en un solo tramo. `dias_semana` guarda días ISO: `1,2,3,4,5` es de
  lunes a viernes.

## Reglas (`identidades/services.py`)

- Solo un `ADMIN_ESCOLAR` activo del plantel, con `step_up: true`, da de alta, desactiva o reactiva.
- El plantel sale del JWT. Ninguna función recibe `institucion_id`.
- `ADMIN_SISTEMA` no tiene membresía.
- La cuenta necesita un perfil. Para `PADRE`, el perfil necesita la foto del documento.
- No se puede desactivar al último `ADMIN_ESCOLAR` activo.
- Desactivar no borra la fila: se reactiva la misma.

## Endpoints

Contrato: [`contracts/openapi-ms-identidades.yaml`](../../contracts/openapi-ms-identidades.yaml).

| Método y ruta | Quién | Para qué |
|---|---|---|
| `GET /api/v1/identidades/membresias/` | `ADMIN_ESCOLAR` | Listar su plantel. Filtros `rol` y `estado`; 20 por página y máximo 100 (`PAGINACION_TAMANO`, `PAGINACION_MAXIMO`). |
| `POST /api/v1/identidades/membresias/` | `ADMIN_ESCOLAR` + `step_up` | Alta |
| `GET /api/v1/identidades/membresias/<id>/` | `ADMIN_ESCOLAR` | Ver una |
| `POST /api/v1/identidades/membresias/<id>/desactivar/` | `ADMIN_ESCOLAR` + `step_up` | Baja. Publica `membresia.desactivada` |
| `POST /api/v1/identidades/membresias/<id>/reactivar/` | `ADMIN_ESCOLAR` + `step_up` | Reactivación |
| `GET /api/v1/identidades/mi-perfil/` | Cualquier rol | Datos propios y, para el guardia, puerta y jornada |

Errores: `{"detalle": "..."}`, salvo los de datos, que van por campo: `{"rol": ["..."]}`.

## Eventos

Al confirmar una baja, publica en `audit.events` (con `shared.event_bus.publicar_evento_auditoria`):

```json
{"tipo": "membresia.desactivada", "categoria": "OPERATIVA", "institucion_id": 1, "actor_id": 10,
 "resultado": "EXITO", "detalle": {"membresia_id": 7, "usuario_id": 20, "rol": "GUARDIA"}}
```

Si RabbitMQ no responde, la baja se mantiene y el fallo queda en el log.

## Pendiente

- Comprobar que la puerta pertenece al plantel (necesita `ms-instituciones`).
- Registrar el servicio en `docker-compose.yml` y en el gateway.

## Pruebas

No necesitan SQL Server, Redis ni RabbitMQ:

```bash
cd services/ms-identidades
pip install -r requirements.txt
pytest
```

Para regenerar el contrato después de cambiar un endpoint:

```bash
PYTHONPATH=../.. python manage.py spectacular --settings=tests.settings \
  --file ../../contracts/openapi-ms-identidades.yaml --validate --fail-on-warn
```
