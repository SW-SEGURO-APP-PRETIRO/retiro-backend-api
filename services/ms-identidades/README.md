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
| `POST /api/v1/identidades/padres/` | `ADMIN_ESCOLAR` + `step_up` | Alta de un padre con cuenta: `multipart/form-data` con la foto del documento. Ver [Alta de padre y guardia](#alta-de-padre-y-guardia) |
| `POST /api/v1/identidades/guardias/` | `ADMIN_ESCOLAR` + `step_up` | Alta de un guardia con cuenta, puerta y jornada |
| `POST /api/v1/identidades/administradores/` | `ADMIN_ESCOLAR` + `step_up` | Alta de otro administrador escolar del mismo plantel, con cuenta. No abre una postulación |
| `POST /api/v1/identidades/cuidadores-fijos/` | `ADMIN_ESCOLAR` + `step_up` | Cuenta del cuidador fijo. La llama `ms-cuidadores` al aprobarlo, con el JWT del administrador; responde `perfil_id` |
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
| `GET padres/<perfil_id>/?institucion_id=N` | Cédula y nombres de un `PADRE` activo en ese plantel, para que `ms-cuidadores` cree su pase de titular. Si no lo es, 404 sin decir por qué. |
| `GET padres/<perfil_id>/foto-documento/?institucion_id=N` | Foto del documento de un `PADRE` activo en ese plantel, descifrada solo en la respuesta (`no-store`), para que `ms-retiros` la muestre al validar el QR del propio padre. Si no lo es, 404 sin decir por qué. |
| `GET membresias/?rol=&institucion_id=&estado=&usuario_id=3,8,15` | Para el `ADMIN_SISTEMA` (BE-1.10): `usuario_id`, `rol`, `institucion_id` y `estado`, con páginas. Filtros opcionales y combinables; hasta 100 ids. Sin datos personales. |
| `POST administradores/sustituir/` | BE-1.10: en una transacción activa al nuevo `ADMIN_ESCOLAR` (crea o reactiva su membresía) y da de baja al anterior, con los avisos de `desactivar/`. El nuevo debe tener perfil y rol de plantel (lo crea `perfiles/`, que ya lo deja activo; o tuvo el rol y se reactiva). 409 si el anterior no es administrador activo del plantel, si el nuevo tiene otro rol activo o ninguna membresía (es `ADMIN_SISTEMA`), o si son la misma cuenta. 404 si el nuevo no tiene perfil. |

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

## Alta de padre y guardia

BE-1.8 y BE-1.9. El administrador escolar crea la cuenta, el perfil y la membresía en una sola petición. Lo mismo
vale para otro administrador del plantel (`/administradores/`), sin foto ni jornada:

1. Se valida todo antes de llamar a otro servicio: `step_up`, cédula, jornada y foto.
2. `ms-auth` crea la cuenta `PENDIENTE` (`POST /api/v1/auth/internos/cuentas/`). Con ella nadie puede ingresar.
3. Aquí se guardan juntos el perfil y la membresía. La foto del padre se limpia de metadatos, se cifra con
   Fernet (`FERNET_KEY`) y va a MinIO; la base solo guarda la clave del objeto. Publica `membresia.creada`.
4. `ms-auth` activa la cuenta y envía la clave temporal por correo (`.../cuentas/<id>/activar/`). La clave
   nunca pasa por este servicio: la respuesta solo dice `"clave_temporal": "ENVIADA"`. En el primer ingreso
   hay que cambiarla y enrolar TOTP.

| Respuesta | Cuándo |
|---|---|
| 201 | Alta completa. |
| 200 | La misma alta, con los mismos datos, ya estaba guardada con la cuenta pendiente: solo se reenvió la clave. Repetirla no cambia la foto. |
| 409 | El correo ya tiene una cuenta, la cédula ya es de otra persona, la cuenta ya tiene un rol activo, o se repite un alta pendiente con otros datos. |
| 503 | Falta `ms-auth`, MinIO o la llave Fernet. Si el alta quedó guardada sin enviar la clave, el detalle lo dice: repetir la misma alta la envía. |

Límite conocido: si se repite un alta ya guardada con la misma cédula pero con **otro correo**, responde 409, pero
`ms-auth` ya creó una cuenta `PENDIENTE` para ese correo. Nadie puede ingresar con ella: no tiene clave ni perfil.
Evitarlo exigiría saber el correo antes de llamar a `ms-auth`, y este servicio no lo guarda.

Cuenta ya **activada**: `ms-auth` solo devuelve la misma cuenta mientras está `PENDIENTE`; después responde 409
con su `usuario_id` en `error.detalles` (#105). Para el **cuidador fijo** (`ms-cuidadores` repite el alta si no
recibió el `perfil_id`), si esa cuenta ya tiene el perfil con la misma cédula y los mismos datos, y la membresía
`CUIDADOR_FIJO` activa en este plantel, se responde 200 con el mismo `perfil_id` y `clave_temporal: CUENTA_ACTIVA`:
no se envía otra clave. Si algo no coincide, sigue el 409: el correo puede ser de otra persona. Para los demás roles,
repetir un alta con la cuenta ya activa es 409.

Variables: `MS_AUTH_URL`, `MS_AUTH_TIMEOUT_SECONDS`, `FERNET_KEY` o `FERNET_KEY_PATH`, y `MINIO_*` (ver
[`.env.example`](.env.example)). Sin ellas, estas dos rutas responden 503 y el resto del servicio funciona igual.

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
