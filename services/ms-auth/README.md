# ms-auth

Credenciales, segundo factor y emisión de JWT RS256. Base: `db_auth`. El contrato es [`auth.openapi.json`](../../contracts/auth.openapi.json) y [`jwt.md`](../../contracts/jwt.md).

## Qué hace hoy

| Ruta (`/api/v1/auth/`) | Para qué |
|---|---|
| `ingresar/` | Clave y TOTP. Devuelve tokens, o un ticket si falta cambiar la clave o enrolar. |
| `cambiar-contrasena-temporal/`, `enrolar-totp/`, `confirmar-enrolamiento/` | Primer ingreso. |
| `refresh/` | Access nuevo de 15 minutos a cambio del refresh. |
| `cerrar-sesion/` | Revoca el refresh y todos los access que salieron de él. |
| `reautenticar/` | Pide clave y TOTP. Devuelve un access con `step_up` por 5 minutos. |
| `solicitar-recuperacion/`, `confirmar-recuperacion/` | Token de un solo uso por correo, 15 minutos. |

Para otros servicios, con `X-Internal-Service-Token` y sin pasar por el gateway:

| Ruta (`/api/v1/auth/internos/`) | Cuerpo | Para qué |
|---|---|---|
| `postulantes/` | Datos y `password_hash` | `ms-instituciones` registra al primer administrador. Devuelve `usuario_id`. |
| `postulantes/<institucion_id>/activar/`, `desactivar/` y `compensar/` | `institucion_id`, `usuario_id` | Aprobar, deshacer la aprobación o borrar la cuenta. |
| `cuentas/` | `correo` | Crea una cuenta `PENDIENTE`. Devuelve `usuario_id`. Si el correo ya se usa, 409 con `error.detalles.usuario_id`: la cuenta que lo tiene, para comprobar si es la misma alta repetida. `detalles` va vacío si es de un administrador del sistema. |
| `cuentas/<usuario_id>/activar/` | `{}` | Envía la clave temporal y activa. Si la clave venció, envía otra. |

Orden para dar de alta a un padre, guardia o cuidador fijo: `cuentas/`, guardar perfil y membresía en `ms-identidades`, y al final `activar/`. Así nadie recibe una clave de una cuenta incompleta.

## Crear un administrador del sistema

Solo con este comando, dentro del servidor. Ninguna ruta HTTP puede hacerlo.

```bash
docker compose exec ms-auth python manage.py crear_admin_sistema --correo admin@example.com --cedula 1710034065 --nombres Ana --apellidos Paz
```

Envía una clave temporal al correo y no la muestra en pantalla. Si falla a medias, se puede repetir. No asciende una cuenta que ya existe. Necesita `ms-identidades` en marcha y un servidor de correo configurado.

## Administrar cuentas (BE-1.10)

Solo `ADMIN_SISTEMA`. El código está en `cuentas/administracion.py`.

| Ruta (`/api/v1/auth/`) | Exige | Para qué |
|---|---|---|
| `GET cuentas/?rol=&institucion_id=&estado=&pagina=` | Access vigente | Lista 20 por página, con las claves temporales pendientes y su vencimiento. Nunca la clave. |
| `POST cuentas/<usuario_id>/bloquear/` | `step_up` | Revoca sus tokens y avisa a `ms-retiros` para que invalide sus pases. |
| `POST cuentas/<usuario_id>/desbloquear/` | `step_up` | Devuelve la cuenta al estado que tenía. |
| `POST cuentas/<usuario_id>/sustituir/` | `step_up` | Cambia a ese administrador escolar por otro. |

- **La firma del access no basta:** en cada petición se mira en Redis que no esté revocado, y en la base que la cuenta siga `ACTIVA` y sea `ADMIN_SISTEMA`.
- **Siempre queda un `ADMIN_SISTEMA`:** nadie puede bloquearse a sí mismo, y quien bloquea se comprueba otra vez con las dos filas bloqueadas en la base. Si dos se bloquean a la vez, solo uno lo logra.
- **`estado_previo`:** guarda el estado anterior al bloqueo. Sin él, bloquear y desbloquear a un postulante `PENDIENTE` lo activaría sin que nadie apruebe su plantel.
- **Desbloquear no revive sesiones:** si Redis falló al bloquear, los tokens que quedaron se revocan antes de desbloquear.
- **Bitácora:** `cuenta.bloqueada`, `cuenta.desbloqueada`, `cuenta.sustituida` y `auth.permiso_denegado` (otro rol o sin `step_up`).

Bloquear al único administrador escolar de un plantel sí se permite: si su cuenta está comprometida, hay que cortarla. Después se sustituye.

### Filtrar por rol e institución

El rol y el plantel viven en `ms-identidades` (`GET internos/membresias/`).

- Solo cuentan las membresías **activas**. Quien dejó de ser guardia no sale con `rol=GUARDIA`.
- Se leen todas las páginas del filtro, se cruzan con el estado de la cuenta y al final se divide en páginas de 20. Así `total` y `paginas` son los reales.
- Si `ms-identidades` no responde, su total cambia a mitad de la lectura o devuelve algo que no se pidió, 503. Nunca una lista sin filtrar o incompleta.
- `rol=ADMIN_SISTEMA` se resuelve aquí, porque ese rol no tiene membresía ni plantel.
- Más de 5000 membresías responde 400: hay que agregar la institución. Un filtro vacío (`?rol=`) también.

### Sustituir a un administrador escolar

El código está en `cuentas/sustitucion.py`. El nuevo se indica de una sola forma:

```json
{"institucion_id": 7, "nuevo_usuario_id": 31}
{"institucion_id": 7, "persona": {"correo": "luis@example.com", "cedula": "1710034065", "nombres": "Luis", "apellidos": "Vera", "telefono": ""}}
```

`nuevo_usuario_id` sirve para quien es o fue administrador del plantel. `persona` crea la cuenta y le envía su clave temporal.

- **El plantel nunca queda en cero:** el anterior sale solo cuando el nuevo ya está `ACTIVA` y con una clave que sirve. Si el correo falla, el anterior sigue.
- **Si algo falla a medias:** responde 503 y pueden quedar los dos activos, nunca ninguno. Repetir la misma petición completa lo que faltó, sin crear otra cuenta.
- **Si se perdió la respuesta:** `ms-identidades` responde 409 al repetirla. Se mira cómo quedaron las dos cuentas: el anterior de baja y el nuevo activo es una sustitución hecha, y responde 200. Lo demás es un conflicto real.
- **Clave vencida:** si el nuevo no entró en 72 horas, repetir la sustitución le envía otra clave.
- **Una a la vez por plantel:** un candado en Redis (`sustitucion:<institucion_id>`, 120 s como máximo) evita que la que pierde deje un administrador de más.
- **Plantel sin aprobar:** 409. Si no, el nuevo entraría sin que nadie apruebe el plantel.
- **Sesiones del anterior:** las cierra `membresia.desactivada`, que publica `ms-identidades`.

Cada 409 lleva la causa en `error.detalles.motivo`; la lista está en el contrato. Usa las rutas internas de `ms-identidades`.

## Aviso `cuenta.bloqueada`

Lo recibe `ms-retiros` por la cola `retiros.revocaciones`, para invalidar los pases de esa cuenta.

```json
{"event_id": "…", "version": "1.0", "tipo": "cuenta.bloqueada", "ocurrido_en": "2026-12-26T20:40:00-05:00", "institucion_id": null, "actor_id": 1, "usuario_id": 31}
```

`institucion_id` va en `null` porque la cuenta es global. Puede llegar repetido: la segunda vez `ms-retiros` no encuentra nada nuevo que anular.

El aviso se guarda en `AvisoPendiente`, en la misma transacción que el bloqueo, y solo lleva ids. Al confirmarse se cortan los tokens y se escribe la marca; después se intenta enviar solo ese aviso. Uno cuyo cuerpo no se puede leer se deja en la tabla y no frena a los demás. Si RabbitMQ no responde, la cuenta queda bloqueada, la llamada termina igual y `ms-auth-avisos` lo reintenta:

```bash
python manage.py enviar_avisos
```

Si Redis no responde, se responde 503: pueden quedar tokens sin revocar. Repetir la llamada cierra lo que faltó. El aviso, si todavía no salió, sigue en la tabla.

## Cierre de sesiones por `auth.revocaciones`

Lo hace un proceso aparte, `ms-auth-worker` en `docker-compose.yml`:

```bash
python manage.py consumir_revocaciones
```

| Aviso | Lo publica | Qué cierra |
|---|---|---|
| `institucion.estado` con `revocar_tokens: true` | `ms-instituciones` | Los tokens de ese plantel. |
| `membresia.desactivada` | `ms-identidades` (con reintento: `ms-identidades-worker`) | Los tokens de esa cuenta en ese plantel. |

- **Volver a entrar no depende del aviso.** Antes de entregar un token, `tokens.py` mira si el plantel está en `instituciones_suspendidas` (Redis). Así, un aviso atrasado no abre ni bloquea un plantel. Si Redis no responde, 503.
- **Ingreso simultáneo:** el token se anota primero y después se mira la suspensión. O el ingreso ve la suspensión, o el proceso ve el token.
- **Aviso repetido:** se descarta por `event_id`. **Atrasado:** puede cerrar también una sesión abierta tras reactivar ese mismo plantel; la persona ingresa otra vez.
- **Mal formado:** termina en `auth.revocaciones.dlq` y el proceso sigue. Conviene revisar esa cola: un aviso ahí es una sesión que quizá no se cerró.
- **Redis o la base caídos:** el proceso espera y repite cada 5 segundos, sin perder el aviso.
- **Sesiones anteriores a este cambio:** no tienen plantel anotado y no se pueden renovar; hay que ingresar una vez más. Su access vence solo, en 15 minutos como máximo.
- Cada cuenta cerrada deja `cuenta.sesiones_cerradas` en la bitácora, con motivo `plantel_suspendido` o `membresia_desactivada`.

## Logs y bitácora

Cada hecho de seguridad deja dos rastros (`cuentas/auditoria.py`):

1. **Una línea en el log:** `docker compose logs -f ms-auth`.
2. **Un evento en `audit.events`:** `ms-auditoria` lo guarda en la tabla `EventoAuditoria` de `db_auditoria`, encadenado por hash. Va como `TECNICA` e `institucion_id` 0, que es lo que ve `ADMIN_SISTEMA`.

```
2026-12-26 21:10:04 WARNING cuentas.auditoria: auth.login resultado=FALLO cuenta=31 motivo=ingreso ip=190.12.3.4
```

| Tipo | Cuándo |
|---|---|
| `auth.login` | Ingreso correcto o fallido. |
| `auth.totp_invalido` | Clave correcta y código incorrecto. |
| `auth.bloqueo` | Tercer fallo seguido, al ingresar o al reautenticarse. |
| `auth.reautenticacion`, `auth.cierre_sesion` | Uso de esas rutas. |
| `auth.enrolamiento`, `auth.cambio_contrasena`, `auth.recuperacion` | Primer ingreso y recuperación. |
| `auth.permiso_denegado` | Alguien sin el rol o sin `step_up` intentó administrar cuentas. |
| `cuenta.creada`, `cuenta.activada`, `cuenta.desactivada`, `cuenta.eliminada`, `cuenta.bloqueada`, `cuenta.desbloqueada` | Cambios de la cuenta. |
| `cuenta.sustituida` | Un administrador escolar fue sustituido, o el intento no se pudo hacer. La cuenta es la del que sale. |

- La cuenta va por su id. Nunca se escribe un correo, una clave, un código ni un token.
- El motivo de un fallo se ve aquí, no en la respuesta: quien ingresa recibe siempre el mismo mensaje.
- Los errores 5xx y las llamadas fallidas a otros servicios salen como `ERROR`, con el tipo de la causa.
- El envío va en segundo plano. Si RabbitMQ no responde, el ingreso sigue y el hecho queda solo en el log.

## De qué depende

- **`ms-identidades`:** da el rol y el plantel (`cuentas/identidades.py`). Si no responde, 503 al ingresar con una cuenta enrolada, al cambiar una clave, al registrar un postulante, al filtrar cuentas por rol o institución y al sustituir a un administrador.
- **`ms-instituciones`:** da el nombre del colegio (`cuentas/instituciones.py`). Si no responde, el cambio de clave da 503 en vez de aceptar una clave sin comprobar.
- **Correo:** en `docker-compose.yml` es el único microservicio que también está en la red `edge`, porque `backend_internal` no tiene salida a internet. Sin `EMAIL_HOST` no se envía nada y las altas responden 503.

## Decisiones de seguridad

- **Bloqueo:** 3 fallos seguidos de clave o TOTP bloquean 15 minutos. La fila se bloquea en la base, así que los intentos simultáneos cuentan todos. Con un correo inexistente no hay nada que bloquear y la respuesta es la misma.
- **Respuesta única:** todo ingreso fallido devuelve el mismo 401, y se calcula un hash aunque la cuenta no exista. Se calcula antes de bloquear la fila, para que varios intentos a la vez no tarden más cuando la cuenta existe.
- **Sesiones:** cada token se anota en Redis (`sesiones:<usuario_id>`) antes de entregarlo y con la cuenta bloqueada en la base. Así, un bloqueo simultáneo no deja tokens sin revocar.
- **Reautenticación:** 3 fallos la bloquean 15 minutos, sin afectar al ingreso. El código con el que se ingresó no sirve otra vez.
- **Bloqueo por fallos:** no cierra las sesiones abiertas; si lo hiciera, cualquiera que sepa el correo podría sacar a su dueño. Bloquear la cuenta y recuperar la clave sí las cierran.
- **Recuperar la clave no quita el bloqueo por fallos:** si lo quitara, quien controle el correo tendría más intentos para adivinar el código TOTP. Quien se bloqueó por olvidar su clave la recupera y espera lo que falte de los 15 minutos.
- **TOTP de un solo uso:** `totp_ultimo_paso` guarda el último paso aceptado. Quien acaba de usar un código espera al siguiente (hasta 30 s).
- **Tickets y tokens:** solo se guarda su SHA-256. Un ticket deja de servir si la clave cambia después de emitirlo.
- **JSON mal formado:** siempre responde 4xx, también con miles de niveles anidados (`cuentas/parsers.py`).
- **Correo:** siempre con TLS. El enlace lleva el token tras `#`, que el navegador no envía al servidor. Hay un máximo de 3 correos por cuenta cada 15 minutos.
- **Clave temporal:** 16 caracteres de `secrets`, 72 horas. No sale en ninguna respuesta ni en los registros.
- **Un rol por cuenta:** quien necesite dos usa dos cuentas, con correos distintos. Una cuenta con dos membresías activas no ingresa.
- **Postulantes:** `institucion_postulada_id` ata la cuenta a su plantel. Se compensa por plantel y no por correo, porque el correo que choca puede ser de otra persona.
- **Política de claves:** `shared/contrasenas.py`, la misma que usa `ms-instituciones`.

## Pruebas

```bash
cd services/ms-auth
python -m pytest
```

Toda respuesta pública de cualquier prueba se compara con `contracts/auth.openapi.json` (`tests/contrato.py`): si una ruta responde algo que el contrato no dice, la prueba falla. Este contrato se escribe a mano y no se genera con `manage.py spectacular`; si cambias una ruta, un campo o un código de respuesta, actualízalo en el mismo cambio.
