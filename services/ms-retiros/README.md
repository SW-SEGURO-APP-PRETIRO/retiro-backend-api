# ms-retiros

Pases QR y retiros. Base propia: `db_retiros`, con cuatro tablas de dominio y una cola de objetos
que se subieron y no quedaron en un retiro. **Emite** pases (BE-3.1, #31), también
de hermanos, los **anula** ante una revocación (BE-3.3, #33), los **valida en la puerta** (BE-3.4, #34)
y **registra la entrega** con una foto cifrada (BE-3.5, #35).

- `SesionSalida`: sesión del QR dinámico de un padre o de un fijo. No es la jornada del guardia.
- `PaseQR`: un código. El dinámico tiene una fila por rotación; el estático, una para todo su rango.
- `PaseEstudiante`: estudiante del pase, con su propia autorización.
- `Retiro`: entrega de un estudiante. La escribe `POST /api/v1/retiros/`. La foto no está en la fila: solo la clave del objeto.

## Endpoints

Contrato: [`contracts/openapi-ms-retiros.yaml`](../../contracts/openapi-ms-retiros.yaml).

| Ruta | Quién | Qué hace |
|---|---|---|
| `POST /api/v1/retiros/sesiones/` | `PADRE` con su propio pase, `CUIDADOR_FIJO` | Abre la sesión y entrega el primer código. Con varias autorizaciones, es grupal. |
| `POST /api/v1/retiros/sesiones/<id>/rotar/` | El dueño de la sesión | Entrega el siguiente código. La app lo pide antes de cada 30 s. |
| `POST /api/v1/retiros/pases/estaticos/` | El `PADRE` que autorizó al temporal | La primera vez crea el código (201). Después devuelve el mismo (200). |
| `POST /api/v1/retiros/validar/` | `GUARDIA` en su puerta y su jornada | Consume el QR y muestra a quién se entrega. No escribe `Retiro`. |
| `POST /api/v1/retiros/` | El mismo guardia, con el código ya consumido hoy | Registra la entrega y cifra una foto. 201 la primera vez; 200 si se repite el mismo conjunto. |
| `GET /api/v1/retiros/` | `PADRE` vinculado o `ADMIN_ESCOLAR` del plantel | Lista sin la imagen. El guardia y el admin de sistema no entran. |
| `GET /api/v1/retiros/<id>/evidencia/` | Los mismos que la lista | Devuelve la foto descifrada, con `Cache-Control: no-store`. |

La foto es PNG o JPEG, hasta 5 MB. Se cifra con Fernet (`FERNET_KEY_PATH`, fuera de la base y del repo) y cada estudiante queda con su objeto en el bucket `evidencias-retiro`. Quien no va en la lista puede salir ese día con otro pase. Repetir el mismo conjunto el mismo día devuelve las filas ya guardadas. El QR estático deja una entrega nueva cada día del rango. Un proceso aparte, `ms-retiros-retencion`, borra el objeto cuando el día local de la foto más el plazo del plantel ya quedó atrás. Puede adelantarse un poco a N veces 24 horas: borra al empezar ese día, no después. No descifra y no recibe la llave. Si una subida no llega a tener fila, la siguiente vuelta borra ese objeto sin esperar el plazo.

El perfil, el rol y el plantel salen del JWT; si vienen en el cuerpo se ignoran. Ninguna pide `step_up`
(`contracts/jwt.md`). Un pase ajeno responde 404, igual que uno que no existe.

| Código | Caso |
|---|---|
| 403 | Rol no permitido, autorización no vigente, sin vínculo con el estudiante o plantel suspendido. |
| 401 | Sin access válido, o la cuenta se revocó mientras se emitía. |
| 409 | Fuera de horario, hermanos que no se pueden agrupar, sesión terminada, pase alterado, o ya no hay copia del código estático. |
| 503 | No responde una dependencia. No se emitió nada. |

## Horario (`retiros/horario.py`)

Con el reloj del servidor y la zona horaria del plantel. La hora de salida es la especial del
estudiante o, si no tiene, la de su curso.

| Pase | Se genera | Vence |
|---|---|---|
| Normal | De 06:00 a la hora de salida, ambas incluidas | Hora de salida + holgura |
| Anticipada | Antes de la hora de salida | 20 minutos después de abrirla |
| Temporal | Desde que se autoriza hasta el fin del rango | Cada día, a la hora de salida + holgura |

- Cada código dinámico dura 30 s, o menos si la sesión termina antes. Al rotar, el anterior deja de valer.
- Abrir otra sesión de la misma autorización cierra la anterior: solo hay un código dinámico vivo.
- La hora y la holgura se leen al emitir. Si el colegio las cambia después, los pases ya emitidos no cambian.

## Pases grupales

`autorizacion_ids` admite hasta `MAX_HERMANOS_POR_PASE` (10 por defecto), una por estudiante. Un solo código sirve para todos y se consume una vez.

| Regla | De dónde sale |
|---|---|
| Mismo padre, si pide el `PADRE` | Cada autorización es su pase de titular (`ms-cuidadores`) y tiene vínculo vigente (`ms-estudiantes`). |
| Mismo padre, si pide el `CUIDADOR_FIJO` | `solicitada_por_perfil_id` de cada autorización (`ms-cuidadores`). A un fijo lo pueden autorizar varias familias. |
| Misma hora de salida | La especial de cada estudiante o la de su curso. |

- Nada de eso se lee del cuerpo. Si no se pueden agrupar, 409; si una no es suya, 404; si una no está vigente, 403.
- Al rotar se comprueban todas otra vez. En la puerta también: si falla una, no sale nadie con ese código.
- Abrir una sesión cierra las que incluyan a cualquiera de esos estudiantes con esa autorización.
- El estático no es grupal: `ms-cuidadores` registra a cada temporal para un solo estudiante.

## Avisos (`retiros/publicacion.py`)

Al abrir una sesión, al crear el estático y al confirmar una entrega, el aviso queda en `AvisoPendiente` dentro de la misma transacción. Son `pase.emitido` y `retiro.confirmado`, cada uno en `audit.events` y en `notificaciones.eventos`, con el mismo `event_id`. Rotar no avisa: es el mismo pase con otro token. Volver a mostrar el estático, o repetir la misma entrega, tampoco.

El cuerpo lleva identificadores y la frase genérica de la bandeja. En la copia de auditoría van también la categoría, el resultado y la IP. No lleva nombres, cédula, token ni la clave de la foto. `pase.emitido` va a la cuenta que pidió el pase (`emisor_id`). `retiro.confirmado` va a la cuenta del padre que pidió la autorización, retire quien retire: la verificación interna trae su perfil y `ms-identidades` devuelve el `usuario_id`. La cédula y los nombres de esa respuesta no se copian. Si el perfil ya no es un padre activo, queda la auditoría y no el aviso. El texto de la pantalla bloqueada lo arma `ms-notificaciones`.

El primer intento sale en otro hilo, para que un broker que no contesta no deje esperando la respuesta. Si RabbitMQ no responde, el pase o la entrega ya quedaron. Un proceso aparte, `ms-retiros-avisos`, lo reintenta. La espera, el lote y el arriendo salen de `AVISOS_ESPERA_SEGUNDOS`, `AVISOS_LOTE` y `AVISOS_ARRENDAMIENTO_SEGUNDOS`.

```bash
python manage.py enviar_avisos
```

Dos envíos a la vez no publican la misma fila: queda arrendada. Si el proceso muere después de que el broker aceptó y antes de borrar, el reintento repite el mismo `event_id`. Un cuerpo ilegible se aparta al agotar `AVISOS_MAX_INTENTOS_CUERPO` y no frena al resto. Un fallo de red no aparta: se reintenta.

## Revocaciones (`retiros/revocaciones.py`)

Las aplica un proceso aparte, `ms-retiros-worker` en Compose, que lee la cola `retiros.revocaciones`:

```bash
python manage.py consumir_revocaciones
```

| Aviso | Quién lo publica | Qué pases anula |
|---|---|---|
| `cuenta.bloqueada` | `ms-auth` | Los que pidió esa cuenta, en todos los planteles |
| `membresia.desactivada` | `ms-identidades` | Los que pidió esa cuenta en ese plantel |
| `autorizacion.revocada` | `ms-cuidadores` | Los que incluyen esa autorización. Un grupal muere entero; se abre otro con los demás. |

- El pase queda `ANULADO`, su firma se renueva y su sesión se cierra. Uno ya usado sigue `USADO`.
- **Los estáticos del temporal caen con la cuenta del padre que los pidió.** `docs/system-requirements.md` (FMT_REV.1)
  exige invalidar «sus pases» al bloquear y «los pases activos asociados» al dar de baja, y del temporal responde
  el padre. Los del fijo no: tiene su propia cuenta y lo aprobó el colegio.
- Si la cuenta vuelve, el padre pide el estático otra vez y recibe **otro** código. Si el anterior ya se usó hoy, el
  nuevo empieza a servir mañana.

**Cómo se une una cuenta con sus pases.** El aviso trae `usuario_id`, y el pase guardaba solo `cuidador_id`. Ahora
guarda `emisor_id` (el `sub` del JWT) y `acceso_emitido_en` (cuándo se emitió ese access). Ambos entran en la firma.

**Avisos viejos, repetidos o desordenados.** Un aviso anula solo lo emitido con un access anterior a su `ocurrido_en`.
No se compara `creado_en`: con un access viejo se puede emitir justo después del bloqueo, mientras el aviso viaja, y ese
pase debe morir. Repetir un aviso no encuentra nada nuevo que anular, así que no se guarda cuáles se atendieron.

**A la vez que una emisión (`retiros/vigencia.py`).** Una petición puede pasar el control de acceso, esperar a otros
servicios y crear el pase cuando la revocación ya se atendió. Para eso:

1. El worker y la emisión toman el mismo turno (`sp_getapplock`) por cuenta y por autorización.
2. Quien bloquea o da de baja, y también el worker, dejan en Redis una marca de 30 minutos. La emisión y la puerta la miran antes de entregar o aceptar el código.

Orden de los bloqueos en todo el servicio: cuenta, autorizaciones de menor a mayor, `SesionSalida`, `PaseQR`.

**Fallos.** Un aviso mal formado va a `retiros.revocaciones.dlq`. Si no responden Redis o la base, el worker espera y
repite: no lo pierde. Un pase con la firma mala no se vuelve a firmar; se cierra su sesión y queda en el log.

**Límites**

- Si Redis responde, la puerta niega el estático en cuanto `ms-auth` bloquea la cuenta o `ms-identidades` da de baja
  la membresía, aunque el worker o RabbitMQ estén caídos. Los dinámicos tampoco rotan: el access ya no sirve.
  Una autorización revocada se niega siempre, porque la puerta pregunta a `ms-cuidadores`.
- `ms-cuidadores` pierde `autorizacion.revocada` si RabbitMQ no responde al revocar (su README lo anota).
- Los mensajes de RabbitMQ no van firmados: quien tenga su contraseña puede anular pases, pero no crearlos.
- La migración `0003` anula los pases anteriores a guardar el emisor. No parecen alterados: la puerta dice que ya no
  sirven, y el padre puede pedir otra vez el estático de esa autorización.

## El código (`retiros/tokens.py`)

`secrets.token_urlsafe(32)`: 256 bits de azar, 43 caracteres. No contiene ids, nombres ni fechas, y no
se deriva de ningún dato. La base guarda solo su SHA-256. El código en claro va únicamente en la
respuesta, con `Cache-Control: no-store`, y nunca en los logs.

### Cómo se vuelve a mostrar el estático (`retiros/copias.py`)

El temporal usa el mismo código todos los días, pero con el hash no se puede reconstruir. La copia se
guarda **cifrada en Redis**, no en la base, y se borra sola cuando vence el pase.

| Alternativa | Por qué no |
|---|---|
| Calcularlo con una HMAC del id | No es azar nuevo: quien tenga la llave puede calcular todos los códigos. |
| Guardarlo cifrado en la base | La base debe guardar solo el hash. |
| Mostrarlo una sola vez | Si el padre pierde la imagen, se queda sin código. |
| Crear otro al volver a mostrarlo | Dejaría sin efecto el que ya compartió. |

- La llave de cifrado se deriva con HKDF de `HMAC_PASES_KEY`, que solo tiene este servicio. No se usa la
  Fernet compartida: otros servicios la tienen y entran al mismo Redis.
- Al leer la copia se comprueba que su hash sea el del pase.
- **Límite:** si Redis pierde los datos, el código ya compartido sigue valiendo, pero no se puede volver a
  mostrar (409). El padre revoca la autorización y crea otra.

## Firma de los pases (`retiros/firma.py`)

HMAC-SHA256 con `HMAC_PASES_KEY`, distinta de la llave de autorizaciones. Cubre todos los campos de
`PaseQR`, sus estudiantes con su autorización y los límites de su `SesionSalida`. Así se detecta un
cambio hecho por SQL. No detecta que se restaure una fila antigua completa con su firma.

Regla para quien escriba en estas tablas (BE-3.2 a BE-3.5): comprobar la firma, cambiar y volver a
firmar en la misma transacción. Nunca volver a firmar una fila con la firma mala.

## Consumo (`retiros/consumo.py`)

`consumir(guardia, codigo, puerta_id=…, puerta_asignada_id=…, deps=…)` acepta el código y lo gasta en la misma
transacción, o lanza el motivo del rechazo. No registra el `Retiro`: eso lo escribe la confirmación.

**No llamar a `consumir()` dentro de otra `transaction.atomic()`** (BE-3.4 y BE-3.5). La marca de Redis se
pone al confirmar el consumo; si una transacción externa se deshace después, la marca queda y el
siguiente escaneo legítimo se rechaza como fila restaurada, con alerta. Si hiciera falta guardar el
`Retiro` en la misma transacción, primero hay que pasar la marca a `transaction.on_commit`.

| Pase | Al consumirlo | Cuándo vuelve a servir |
|---|---|---|
| Dinámico | Queda `USADO` y se cierra su sesión | Nunca |
| Estático | Se anota `ultimo_dia_consumido`; sigue `VIGENTE` | Al día siguiente del plantel, dentro del rango |

Se comprueba en este orden: puerta, formato, plantel, firma, consumo, vencimiento y autorización en
`ms-cuidadores`. Con la fila bloqueada se repiten la firma, el consumo y el vencimiento, y se comprueba que
la sesión del dinámico siga `VIGENTE`. Un estático que llega antes de su primer día se rechaza con
`AutorizacionNegada` a cualquier hora, no como vencido.

| Excepción | Caso | ¿Cuenta para las alertas? |
|---|---|---|
| `PaseInvalido` | No existe, es de otro plantel o fue alterado. Mismo mensaje en los tres. | Sí |
| `PaseConsumido` | Repetido: ya se usó; el estático, hoy. También si además venció. | Sí |
| `PaseVencido` | Nadie lo usó y ya no sirve. Incluye una rotación anterior, una sesión cerrada y uno revocado (motivo `ANULADO` en la bitácora). | No |
| `PuertaEquivocada` | La puerta de la petición no es la asignada al guardia. | No |
| `AutorizacionNegada` | Revocada, bloqueada, fuera del rango o plantel no activo. | No |
| `ServicioNoDisponible` | No responde Redis, `ms-cuidadores` o `ms-instituciones`. | No |

Solo un consumo correcto gasta el código. Ningún rechazo bloquea al guardia.

**Límite diario del estático:** la hora local de `expira_en`, que está firmada. Si el colegio cambia después la
hora de salida, los pases ya emitidos no cambian. No admite salidas cuya holgura pase de la medianoche.

### Qué hace la base y qué hace Redis (`retiros/antirrepeticion.py`)

La base decide: si Redis pierde los datos, un pase usado sigue usado. Redis guarda además una marca por consumo.
Si la fila dice «sin usar» y la marca existe, alguien repuso una fila antigua con su firma, y se rechaza. Esa
protección sí se pierde si Redis se vacía. Sin Redis no se consume nada.

### Alertas y bitácora (`retiros/avisos.py`)

- **3** inválidos o repetidos en 10 minutos en la misma puerta: alerta para `ADMIN_ESCOLAR`. **5**: también para
  `ADMIN_SISTEMA`. Un pase alterado en la base avisa a ambos desde el primero (FDP_SDI.2).
- Van a la cola `alertas.actividad_sospechosa`, con el formato que ya lee `ms-notificaciones` más `puerta_id` y
  `destinos`. **Límite:** `consumir_alertas` todavía ignora `destinos` y envía todas a los dos roles.
- Todo rechazo va a `audit.events`: `qr.rechazado`, o `qr.firma_invalida` si fue alterado. Va sin `actor_id`, con
  el guardia en el detalle: si no, `ms-auditoria` alertaría contra él al tercer fallo.
- Si RabbitMQ no responde, el rechazo se mantiene y el aviso se pierde; queda en el log.

## Otros servicios (`retiros/puertos.py`)

Se consultan en cada emisión y en cada consumo, y fallan cerrados.

| Servicio | Qué se pregunta | Con qué |
|---|---|---|
| `ms-cuidadores` | `internos/autorizaciones/<id>/verificacion/`: si puede retirar hoy | `X-Internal-Service-Token` |
| `ms-cuidadores` | `autorizaciones/<id>/`: qué padre pidió al temporal, o a cada hermano en el grupal de un fijo | JWT |
| `ms-estudiantes` | `<id>/`: vínculo, estado, curso y hora especial | JWT |
| `ms-instituciones` | `mi-institucion/` y `cursos/<id>/`: zona, holgura y hora de salida | JWT |

Al rotar se vuelve a consultar a `ms-cuidadores` y a `ms-estudiantes`: una revocación corta la sesión.

### Lo que todavía no funciona de extremo a extremo

- **Cuidador fijo:** `ms-estudiantes` solo muestra un estudiante a `ADMIN_ESCOLAR` y a su `PADRE`. Al fijo le
  responde 403, así que no hay hora de salida y aquí recibe **503**. Las pruebas usan un puerto simulado.
  Falta que `ms-estudiantes` ofrezca esa consulta.

## Para los siguientes issues

- **#34:** antes de llamar a `consumir`, comprobar rol y jornada, y pedir a `ms-identidades` la puerta asignada.
  Reunir también antes las fotos y los datos: si algo falla después, el código ya está gastado.
- **#34:** el rechazo por llegar antes de la hora va en `_exigir_disponible`, después del consumo y sin contar
  para las alertas.
- **#34:** si agrega `modalidad` a la firma, los pases vigentes dejan de validar, como pasó con la migración `0002`.
- **#35:** la entrega parcial recorre `pase.estudiantes`. Los no entregados abren otro pase ese día.

## Configuración

Las variables están en [`.env.example`](.env.example). En Compose recibe los secretos `jwt_public_key` y
`hmac_pases_key`. La clave debe ser texto de al menos 32 caracteres. Para agregarla sin cambiar las
llaves que ya tienes:

```bash
python scripts/generar_secretos_locales.py --faltantes
```

Después agrega `HMAC_PASES_KEY_FILE=./shared/keys/hmac_pases.key` a tu `.env`; sin ella Compose no arranca.

## Logs

Sesión abierta, código rotado o consumido, estático emitido o mostrado y revocación atendida (INFO); emisión negada o código
rechazado con su motivo, y alertas de la puerta (WARNING); dependencia caída o firma inválida (ERROR). Llevan identificadores, nunca el código, su hash,
el JWT ni nombres.

## Pruebas

Usan SQLite en memoria, sin servicios externos ni llaves reales. Desde esta carpeta:

```bash
pip install -r requirements.txt
pytest
```

- `tests/test_criterios_be31.py`: los criterios de #31.
- `tests/test_seguridad.py`: identidad, autorización, dependencias caídas y firma.
- `tests/test_criterios_be32.py`: los criterios de #32 y los ataques al consumo.
- `tests/test_criterios_be33.py`: los criterios de #33: hermanos, revocaciones y avisos mal formados.
- `tests/test_configuracion.py`: arranque y contrato al día.
- `tests/test_concurrencia.py`: escaneos, emisiones y revocaciones simultáneas. Con SQLite se omiten, porque ahí no demuestran nada.

Para correr la concurrencia hacen falta un SQL Server, un Redis y un RabbitMQ propios y vacíos, nunca los de
Compose: la prueba borra ese Redis y vacía esa cola. Sin `PRUEBAS_RABBITMQ_URL` se omite solo la de la cola.

```bash
PRUEBAS_SQLSERVER_HOST=... PRUEBAS_SQLSERVER_PASSWORD=... PRUEBAS_REDIS_URL=redis://...:6379/0 \
PRUEBAS_RABBITMQ_URL=amqp://... \
  pytest --ds=tests.settings_sqlserver tests/test_concurrencia.py tests/test_criterios_be32.py tests/test_criterios_be33.py
```

Para regenerar el contrato después de cambiar un endpoint:

```bash
PYTHONPATH=../.. python manage.py spectacular --settings=tests.settings \
  --file ../../contracts/openapi-ms-retiros.yaml --validate --fail-on-warn
```
