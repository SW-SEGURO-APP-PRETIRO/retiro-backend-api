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
- Una cuenta tiene un solo rol activo. Quien necesite otro usa otra cuenta, con otro correo.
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
| `GET /api/v1/identidades/perfiles/<id>/` | `ADMIN_ESCOLAR` | Nombre y membresía de un perfil en su plantel, sin cédula. `ms-estudiantes` la usa al vincular a un padre. 404 si no tiene membresía en ese plantel. |

### Para otros servicios

Con `X-Internal-Service-Token` y sin pasar por el gateway. El JWT de una persona no las abre. Sin
`INTERNAL_SERVICE_TOKEN` configurado, no entra nadie.

| Método y ruta (`/api/v1/identidades/internos/`) | Para qué |
|---|---|
| `GET usuarios/<usuario_id>/contexto/` | `perfil_id` y membresías activas. `ms-auth` lo consulta antes de emitir un token. |
| `POST perfiles/` | Perfil y membresía del primer `ADMIN_ESCOLAR`, o solo el perfil de un `ADMIN_SISTEMA`. Repetirla no duplica. |
| `DELETE perfiles/<usuario_id>/` | Deshace esa alta y libera la cédula. No borra a padres, guardias ni cuidadores. |

Errores: `{"detalle": "..."}`, salvo los de datos, que van por campo: `{"rol": ["..."]}`.

## Eventos

Al confirmar una baja, `membresia.desactivada` sale a tres colas.

**Revocación**, una copia para `auth.revocaciones` (`ms-auth` cierra las sesiones de esa cuenta en ese
plantel) y otra para `retiros.revocaciones` (`ms-retiros` invalida sus pases). Formato acordado en #41:

```json
{"event_id": "5f0c7c0e-...", "version": "1.0", "tipo": "membresia.desactivada",
 "ocurrido_en": "2026-12-27T10:29:00-05:00", "institucion_id": 1, "actor_id": 10,
 "membresia_id": 7, "usuario_id": 20, "perfil_id": 18, "rol": "GUARDIA"}
```

- Los ids van como números y no hay nombres, cédula ni correo.
- Cada copia se guarda en `AvisoPendiente`, en la misma transacción que la baja: si la baja se
  revierte, no sale nada. Al confirmarse, se envía enseguida y se borra.
- Si RabbitMQ no responde, la baja se mantiene y el aviso espera. `python manage.py enviar_avisos`
  lo reintenta cada 5 segundos (`--una-vez` envía lo pendiente y termina). En Compose corre como
  `ms-identidades-worker`.
- Un aviso puede llegar dos veces con el mismo `event_id`; el receptor descarta la repetida.

**Auditoría**, en `audit.events` (con `shared.event_bus.publicar_evento_auditoria`):

```json
{"tipo": "membresia.desactivada", "categoria": "OPERATIVA", "institucion_id": 1, "actor_id": 10,
 "resultado": "EXITO", "detalle": {"membresia_id": 7, "usuario_id": 20, "rol": "GUARDIA"}}
```

Si RabbitMQ no responde, la baja se mantiene y el fallo de la auditoría queda en el log.

## Pendiente

- Comprobar que la puerta pertenece al plantel (necesita `ms-instituciones`).
- Registrar el servicio en el gateway.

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
