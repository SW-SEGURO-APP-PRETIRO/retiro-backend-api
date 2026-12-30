# ms-chat

Chat institucional: sala general del plantel, conversaciones privadas, lecturas y presencia (BE-4.5, #42).
Base propia: `db_chat`, con cuatro tablas.

- `SalaChat`: una `GENERAL` por plantel y una `PRIVADA` por pareja de cuentas. `pareja` guarda los dos ids
  (`menor-mayor`) y es única con el plantel y el tipo: dos peticiones a la vez no crean salas repetidas.
- `SalaParticipante`: las dos cuentas de una privada. En la general, quienes han escrito.
- `MensajeChat`: se borra a los 90 días.
- `LecturaMensajeChat`: una fila por persona que leyó el mensaje. El autor no tiene.

Los usuarios y el plantel son ids de otros servicios, sin claves foráneas entre bases.

## Quién entra

`ADMIN_ESCOLAR` y `PADRE`, cada uno en su plantel. `GUARDIA`, `CUIDADOR_FIJO` y `ADMIN_SISTEMA` no participan:
reciben 403 en REST y `4003` en el WebSocket.

El usuario, el rol y el plantel salen del JWT; si vienen en la petición se ignoran. Una sala de otro plantel, o
una privada ajena, responde 404 igual que una que no existe. Ni el `ADMIN_ESCOLAR` lee las privadas de otros.

## REST

Contrato: [`contracts/openapi-ms-chat.yaml`](../../contracts/openapi-ms-chat.yaml).

| Ruta | Qué hace |
|---|---|
| `GET /api/v1/chat/salas/` | La general y mis privadas, con su último mensaje. |
| `POST /api/v1/chat/salas/` | Abre una privada con `destinatario_id` (201) o devuelve la que ya existe (200). |
| `GET`, `POST /api/v1/chat/salas/general/` | Mensajes de la general, o enviar uno. |
| `GET`, `POST /api/v1/chat/salas/<id>/mensajes/` | Lo mismo en una sala. |
| `POST /api/v1/chat/mensajes/<id>/leido/` | Marca como leído. Repetirla no cambia nada. |
| `GET /api/v1/chat/contactos/` | Cuentas con las que tengo una privada. |
| `GET /api/v1/chat/conectados/` | Cuentas de mi plantel con el chat abierto. |

Cada página trae los 50 mensajes más recientes, del más antiguo al más nuevo. Para los anteriores se pasa
`antes_de` con el id del primero.

Al abrir una privada se pregunta a `ms-identidades` si el destinatario tiene una membresía activa en el plantel
con un rol que usa el chat.
Si no responde, la petición termina en 503 y no se crea la sala.

## WebSocket: `/ws/chat/`

Sigue [`contracts/jwt.md`](../../contracts/jwt.md). El primer mensaje lleva el access y debe validarse en 5 segundos:

```json
{"evento": "auth", "token": "<access>"}
```

| El cliente envía | Llega |
|---|---|
| `{"evento": "ping"}` | `{"evento": "pong"}` |
| `{"evento": "chat.enviar", "sala_id": 1, "contenido": "Hola"}` | `chat.mensaje` con `mensaje`, a toda la sala, también a quien escribe |
| `{"evento": "chat.leer", "mensaje_id": 9}` | `chat.leido` con `lectura`, a toda la sala, solo la primera vez |

El servidor también envía `presencia.cambio` (`usuario_id`, `conectado`) al plantel y `error` (`codigo`):
`MENSAJE_INVALIDO`, `EVENTO_DESCONOCIDO`, `SALA_NO_ENCONTRADA` o `MENSAJE_NO_ENCONTRADO`. Un error no cierra el socket.

| Cierre | Caso |
|---|---|
| `4001` | Sin access válido en 5 segundos, `token` en la URL, access vencido o revocado. |
| `4003` | El rol no usa el chat. |
| `1009` | Mensaje de más de 16 384 caracteres. |

La revocación se consulta antes de procesar cada mensaje y antes de entregar cada aviso.

## Contenido y retención

Los mensajes y el nombre de la sala se guardan sin etiquetas HTML (RS-23), hasta 2000 caracteres. Los clientes
igual deben mostrarlos como texto, nunca como HTML.

`python manage.py purgar_mensajes` borra los mensajes de más de 90 días y sus lecturas. En Compose lo repite
`ms-chat-retencion` cada `RETENCION_CHAT_INTERVALO_SEGUNDOS` (3600 por defecto).

## Si falla una dependencia

| Caída | Efecto |
|---|---|
| Redis | No se puede comprobar la revocación: 503 en REST y `4001` en el WebSocket. |
| Aviso en vivo | El mensaje ya está guardado: se lee por REST. |
| `ms-identidades` | No se abren privadas nuevas. Las que existen siguen funcionando. |

## Pruebas

```bash
cd services/ms-chat
pip install -r requirements.txt
PYTHONPATH=../.. python -m pytest -q
```

Usan SQLite, un Redis en memoria y una llave que se genera en cada corrida. Si cambia una ruta, regenerar el contrato:

```bash
PYTHONPATH=../.. python manage.py spectacular --settings=tests.settings --file ../../contracts/openapi-ms-chat.yaml --validate --fail-on-warn
```

## Transición

`ms-notificaciones` ya no sirve el chat (BE-4.6, #43). El gateway envía aquí `/api/v1/chat/*` y `/ws/chat/`.
Lo que un cliente del chat anterior debe cambiar:

| Antes, en `ms-notificaciones` | Ahora |
|---|---|
| Chat y presencia por `/ws/notificaciones/` | Por `/ws/chat/`, un socket aparte. |
| `institucion_id` en la consulta o el cuerpo | Se ignora: sale del JWT. |
| `ADMIN_SISTEMA` en la sala general | No entra al chat. |
| Los 100 mensajes más antiguos | Los 50 más recientes, y `antes_de` para el resto. |
| `POST /salas/` responde siempre 201, o 409 si es a uno mismo | 201 si la crea, 200 si existía, 400 a uno mismo, 404 si es de otro plantel. |
| `conectados` con objetos `{id, es_usted}` | Lista de ids. |

Los mensajes anteriores no se copian a `db_chat`.
