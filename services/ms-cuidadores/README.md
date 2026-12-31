# ms-cuidadores

Cuidadores fijos y temporales. Base propia: `db_cuidadores`, con cuatro tablas.

- `Cuidador`: persona que retira. No guarda correo ni teléfono.
- `AutorizacionCuidador`: permiso de un cuidador para un estudiante, con su estado y su firma.
  Estados: `PENDIENTE`, `APROBADA`, `RECHAZADO`, `REVOCADO` y `COMPLETADA`, como en `docs/`.
- `PropuestaFijo`: datos con los que cada padre registró a un fijo. Guarda el correo cifrado con
  Fernet hasta crear la cuenta y, después, solo su huella HMAC para poder comparar.
- `PersonaBloqueada`: quién no puede retirar a un estudiante. Sus reglas llegan con BE-2.6.

## Registro (`cuidadores/services.py`)

- Solo un `PADRE` con `step_up: true` registra cuidadores. El plantel sale del JWT.
- **Fijo:** una fila por persona y plantel. Si otro padre ya la registró, se reutiliza sin cambiar
  sus datos. `perfil_id` queda vacío hasta que el colegio lo aprueba.
- **Cuenta del fijo** (`activar_fijo`): al aprobarlo, el puerto `Cuentas` crea la cuenta, el perfil
  y la membresía y envía la clave temporal. Se guarda `perfil_id` y se borra el correo cifrado.
  Va fuera de toda transacción con bloqueos; si falla, el correo se conserva para reintentar.
  Al guardar `perfil_id` se vuelven a firmar las autorizaciones de ese fijo, salvo las alteradas.
- **Datos en conflicto:** evita que un padre registre primero la cédula de un cuidador ajeno con su
  propio correo y reciba la clave.
  - Si el nombre o el correo difieren de los válidos, la propuesta queda en `CONFLICTO`, con su foto,
    y se publica `cuidador.conflicto_datos` en `audit.events`, sin datos personales. Tildes,
    mayúsculas y espacios no cuentan.
  - El padre recibe la misma respuesta que en un alta normal. Los endpoints tampoco deben mostrarle
    los datos que registró otro padre: en sus respuestas ve el nombre que él escribió.
  - Sin cuenta creada, un conflicto abierto impide crearla. Con cuenta, solo bloquea al padre cuyos
    datos difieren. `aprobar` lo comprueba con `exigir_sin_conflicto` y responde 409.
  - `resolver_conflicto`: solo un `ADMIN_ESCOLAR` del plantel, con `step_up`, tras verificar a la
    persona. Con cuenta creada no permite aceptar otros datos: antes hay que bloquearla y corregirla
    en `ms-auth`.
  - El detalle de una solicitud pendiente muestra al colegio el correo que recibirá la clave.
  - Si solo se registra el impostor no hay con qué comparar: el colegio debe verificar la identidad y
    el correo también en la primera aprobación.
- **Temporal:** una fila por registro, sin cuenta ni perfil.
- **Titular** (`es_titular`): el propio padre. Usa su perfil, no crea otra cuenta y no guarda foto.

## Autorizaciones (`cuidadores/autorizaciones.py`)

| Operación | Quién | Estado que deja |
|---|---|---|
| Solicitar un fijo | `PADRE` vinculado al estudiante | `PENDIENTE` |
| Crear un temporal, de 1 a 7 días | `PADRE` vinculado al estudiante | `APROBADA` |
| Aprobar o rechazar un fijo | `ADMIN_ESCOLAR` | `APROBADA` o `RECHAZADO` |
| Revocar una vigente | `PADRE` vinculado o `ADMIN_ESCOLAR` | `REVOCADO` |
| Autorizar al propio padre | `ms-estudiantes`, al quedar vigente el vínculo | `APROBADA` |

- Las operaciones de personas exigen `step_up: true`.
- **Cupo:** 5 autorizaciones aprobadas, sin vencer y con la firma correcta por estudiante. No cuentan
  las pendientes, la del propio padre ni una fila alterada. Las operaciones de un mismo estudiante
  pasan de una en una; la foto y la cuenta del fijo se procesan fuera de ese turno.
- **Aprobar:** primero aprueba, lo que reserva el cupo, y después crea la cuenta. Si la cuenta falla,
  responde 503, la autorización queda aprobada y repetir la aprobación reintenta solo la cuenta.
- **Vencimiento:** el temporal sigue `APROBADA`, pero deja de contar al terminar su último día.
- **Firma (`cuidadores/firma.py`):** HMAC-SHA256 con la clave de `HMAC_AUTORIZACIONES_KEY_PATH`, de al
  menos 32 bytes. Cubre la autorización y el cuidador, incluido su `perfil_id`. Si la fila se cambió
  fuera del servicio, la operación se deniega.

## Personas bloqueadas (`cuidadores/bloqueos.py`)

El colegio (`ADMIN_ESCOLAR` + `step_up`) impide que una cédula retire a un estudiante. Mientras el
bloqueo esté activo:

- no se puede solicitar, crear ni aprobar una autorización para esa persona y ese estudiante, ni
  crear el pase del propio padre si es él (409);
- la verificación para `ms-retiros` responde `puede_retirar: false` con `PERSONA_BLOQUEADA`, aunque la
  autorización siga aprobada;
- las autorizaciones no cambian de estado: el padre o el colegio pueden revocarlas, y al levantar el
  bloqueo vuelven a valer.

Levantar el bloqueo lo deja inactivo como historial. Ambos se auditan sin la cédula ni el motivo.

## Retención de la foto (`cuidadores/retencion.py`)

En Compose, `ms-cuidadores-retencion` ejecuta `python manage.py aplicar_retencion` cada hora:

1. Pasa a `COMPLETADA` cada temporal aprobado cuyo último día ya terminó.
2. Borra del almacén la foto del fijo o temporal que no tiene ninguna autorización `PENDIENTE` ni
   `APROBADA`, y las fotos y correos de sus propuestas. Conserva la huella del correo para detectar un
   registro falso posterior. Si nunca tuvo autorizaciones, espera un día.

Si la persona vuelve a ser solicitada, se envía otra foto. Si el almacén falla, la clave se conserva,
el comando termina con error y la siguiente ejecución lo reintenta.

## Endpoints

Contrato: [`contracts/openapi-ms-cuidadores.yaml`](../../contracts/openapi-ms-cuidadores.yaml).

| Método y ruta | Quién |
|---|---|
| `GET /api/v1/cuidadores/autorizaciones/` | `ADMIN_ESCOLAR`: las de su plantel. `PADRE`: las que solicitó y su propio pase. `CUIDADOR_FIJO`: las suyas aprobadas o revocadas. |
| `GET /api/v1/cuidadores/autorizaciones/<id>/` | Los mismos. Incluye la cédula del cuidador. |
| `POST /api/v1/cuidadores/autorizaciones/fijos/` | `PADRE` vinculado + `step_up`. `multipart/form-data` con la foto PNG. |
| `POST /api/v1/cuidadores/autorizaciones/temporales/` | `PADRE` vinculado + `step_up`. `multipart/form-data` con la foto PNG. |
| `POST /api/v1/cuidadores/autorizaciones/<id>/aprobar/` | `ADMIN_ESCOLAR` + `step_up` |
| `POST /api/v1/cuidadores/autorizaciones/<id>/rechazar/` | `ADMIN_ESCOLAR` + `step_up` |
| `POST /api/v1/cuidadores/autorizaciones/<id>/revocar/` | `ADMIN_ESCOLAR`, el `PADRE` que la solicitó u otro representante, + `step_up` |
| `GET /api/v1/cuidadores/bloqueos/` y `GET .../bloqueos/<id>/` | `ADMIN_ESCOLAR`. Filtros `estudiante_id`, `cedula` y `activa`. |
| `POST /api/v1/cuidadores/bloqueos/` | `ADMIN_ESCOLAR` + `step_up` |
| `POST /api/v1/cuidadores/bloqueos/<id>/levantar/` | `ADMIN_ESCOLAR` + `step_up` |
| `GET /api/v1/cuidadores/conflictos/` y `GET .../conflictos/<id>/` | `ADMIN_ESCOLAR`. El detalle incluye los dos correos. |
| `POST /api/v1/cuidadores/conflictos/<id>/resolver/` | `ADMIN_ESCOLAR` + `step_up`. Cuerpo: `{"aceptar": true}` o `false`. |
| `POST /api/v1/cuidadores/internos/titulares/` | Solo `ms-estudiantes`, con `X-Internal-Service-Token`, al quedar vigente el vínculo: `{institucion_id, estudiante_id, perfil_id}`. Crea el pase del propio padre; la cédula y los nombres los lee de `ms-identidades` (`internos/padres/<perfil_id>/`). 409 si no es padre activo del plantel. |
| `GET /api/v1/cuidadores/internos/autorizaciones/<id>/verificacion/?institucion_id=` | Solo `ms-retiros`, con `X-Internal-Service-Token`, antes de emitir, validar o confirmar. Dice si puede retirar hoy y por qué. `solicitada_por_perfil_id` es el padre que la pidió: a él se le avisa de la entrega. |
| `GET /api/v1/cuidadores/internos/autorizaciones/<id>/ficha/?institucion_id=` | Solo `ms-retiros`, con `X-Internal-Service-Token`, para la puerta. Nombres, cédula y foto de quien retira, sin teléfono ni correo. El titular va sin foto: la puerta la pide a `ms-identidades`. 409 si la firma no cuadra. |

El listado admite los filtros `estado`, `tipo` y `estudiante_id`; 20 por página, máximo 100.

## Otros servicios (`cuidadores/puertos.py`)

Todos fallan cerrados: si no responden, no se concede nada y la respuesta es 503.

- **Vínculos:** `GET /api/v1/estudiantes/relaciones-padre-estudiante/?estudiante_id=` en
  `MS_ESTUDIANTES_URL`, con el JWT del padre. Representa si hay un vínculo vigente con ese plantel,
  ese perfil y ese estudiante. Sin `MS_ESTUDIANTES_URL`, nadie representa a nadie.
- **Cuentas del fijo:** al aprobar, `POST /api/v1/identidades/cuidadores-fijos/` en `MS_IDENTIDADES_URL`,
  con el JWT del administrador que aprueba (`ADMIN_ESCOLAR` + `step_up`). `ms-identidades` crea la cuenta en
  `ms-auth`, el perfil y la membresía `CUIDADOR_FIJO`, y envía la clave temporal por correo. Solo se acepta un
  `perfil_id` entero positivo, con el rol y el plantel esperados. Si no responde, 503 y la autorización queda
  aprobada: repetir la aprobación reintenta solo la cuenta. Si el correo o la cédula ya son de otra cuenta, 409.
  Sin `MS_IDENTIDADES_URL`, 503.
  Si la cuenta se creó y activó pero la respuesta con el `perfil_id` no llegó, repetir la aprobación lo recupera:
  `ms-identidades` reconoce la misma alta y devuelve el mismo `perfil_id` sin enviar otra clave.
- **Almacén de fotos:** MinIO/S3 con `MINIO_ENDPOINT_URL`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`,
  `MINIO_BUCKET_DOCUMENTOS` y `MINIO_REGION`; el bucket lo crea `minio-init` en Compose. Las fotos van cifradas con
  Fernet y la clave del objeto no revela la cédula. Sin `MINIO_ENDPOINT_URL`, registrar un cuidador responde 503.
- **Rutas internas:** exigen `INTERNAL_SERVICE_TOKEN`, de al menos 32 caracteres. Vacío: nadie entra.

## Eventos

Al revocar se deja `autorizacion.revocada` para la cola `retiros.revocaciones`, para que `ms-retiros`
anule los pases que incluyen esa autorización. Lleva `version`, `event_id`, `tipo`, `ocurrido_en`,
`institucion_id`, `actor_id`, `autorizacion_id`, `estudiante_id`, `cuidador_id`, `perfil_id` y
`revocada_en`; no lleva nombres ni cédula.

El aviso se guarda como `AvisoPendiente` en la misma transacción que la revocación (outbox, como en
`ms-identidades`). Al confirmarse se intenta enviar enseguida; si RabbitMQ no responde, el worker
`ms-cuidadores-worker` (`python manage.py enviar_avisos`) lo reintenta hasta que sale y luego lo borra.
Puede llegar dos veces con el mismo `event_id`; anular dos veces los mismos pases no cambia nada.

## Foto del documento (`cuidadores/fotos.py`)

Solo PNG: se comprueban la extensión y el tipo MIME. La validación, la limpieza de metadatos y el
cifrado son los de `shared/fotos_documento.py`: cabecera, máximo 5 MB y 20 megapíxeles, mínimo
200 px por lado. La llave se lee de `FERNET_KEY_PATH`; también cifra el correo del fijo y genera su huella.

## Pendiente

- Avisar al colegio cuando se abre un conflicto; hoy queda en auditoría y en `GET .../conflictos/`.
- Mostrar al colegio las dos fotos de un conflicto.
- Corregir en `ms-auth` una cuenta que ya se creó con el correo equivocado.
- Retirar el pase del titular cuando `ms-estudiantes` revoca el vínculo. Hoy `ms-retiros` exige el vínculo vigente antes de emitir al padre.
- Que bloquear una cédula anule al instante los pases ya emitidos. Hoy el pase sigue activo, pero la puerta lo niega: `ms-retiros` consulta la verificación al validar y al confirmar la entrega.

## Configuración

Las variables están en [`.env.example`](.env.example). En `docker-compose.yml` el servicio es `ms-cuidadores` y recibe
`jwt_public_key`, `fernet_key` y `hmac_autorizaciones_key` como secretos.

- **Base de datos:** TLS estricto por defecto (`DB_ENCRYPT=true`, `DB_TRUST_SERVER_CERTIFICATE=false`), con
  `shared/django_settings.py`. En Compose, el certificado de SQL Server lo firma la CA del proyecto
  (`sqlserver_ca.pem`), que el contenedor instala al arrancar.
- **Llaves:** cada una llega en su variable (`JWT_PUBLIC_KEY`, `FERNET_KEY`, `HMAC_AUTORIZACIONES_KEY`) o, si está
  vacía, en el archivo de su ruta `*_PATH`. La clave HMAC debe ser texto, de al menos 32 caracteres; un archivo
  binario no sirve. `scripts/generar_secretos_locales.py` la genera en hexadecimal.

## Pruebas

Usan SQLite en memoria, sin servicios externos ni llaves reales. Desde esta carpeta:

```bash
pip install -r requirements.txt
pytest
```

`tests/test_criterios_be27.py` recorre por HTTP los criterios de BE-2.7 (#30): cupo de 5, bloqueo,
revocación por estudiante, fotos cifradas y su borrado, 403 de `ADMIN_SISTEMA` y que el body no
cambie el plantel, el rol ni el usuario. También falla si el contrato publicado no está al día.

Para regenerar el contrato después de cambiar un endpoint:

```bash
PYTHONPATH=../.. python manage.py spectacular --settings=tests.settings \
  --file ../../contracts/openapi-ms-cuidadores.yaml --validate --fail-on-warn
```
