# ms-notificaciones

Microservicio de notificaciones (HU-25, HU-26, HU-27 del backlog de seguridad), parte de la
arquitectura objetivo de nueve microservicios de `retiro-backend-api`. Base de datos propia:
`db_notificaciones`.

El código actual aún contiene funcionalidades de chat y presencia que se portaron desde el
monolito. Según la arquitectura objetivo, esas funcionalidades y sus datos deberán separarse
en `ms-chat`; `ms-notificaciones` conserva la propiedad de las notificaciones y el despacho
push. Hasta completar el traspaso, este servicio expone REST y WebSocket para las funciones
que todavía conviven en su implementación.

**Importante sobre el chat actual:** el servicio no debe consultar tablas de otros dominios.
Hasta completar su extracción a `ms-chat`, el chat trabaja solo con IDs (`autor_id`,
`destinatario_id`, `usuario_id`); los clientes resuelven esos IDs usando los contratos de
identidades publicados por backend.

## Endpoints

- `GET /health` — sin autenticación, para checks de infraestructura.
- `GET /api/v1/notificaciones/` — historial del usuario autenticado, paginado (HU-26).
- `POST /api/v1/notificaciones/<id>/leida/` — marca una notificación propia como leída (HU-26).
- `POST /api/v1/notificaciones/leidas/` — marca todo el historial propio como leído (HU-26).
- `POST/DELETE /api/v1/notificaciones/dispositivos-fcm/` — registra o elimina el token de FCM
  del dispositivo (push de retiro, HU-25).
- `GET/POST /api/v1/chat/salas/` — listar mis salas generales / iniciar una conversación privada.
- `GET/POST /api/v1/chat/salas/general/` — atajo a la sala general (`?institucion_id=`).
- `GET/POST /api/v1/chat/salas/<id>/mensajes/` — mensajes de una sala específica (general o privada).
- `POST /api/v1/chat/mensajes/<id>/leido/` — marca un mensaje como leído (estado de entrega).
- `GET /api/v1/chat/contactos/` — ids de usuarios con quienes ya comparto alguna sala.
- `GET /api/v1/chat/conectados/` — quién está en línea en mi institución (HU-28).
- `WS /ws/notificaciones/` — notificaciones en vivo (HU-25), chat en vivo, alertas de
  actividad sospechosa a administradores (HU-27) y presencia (HU-28). El contrato de los
  clientes nuevos está en `contracts/jwt.md`: el access va en el primer mensaje JSON
  `{"evento":"auth","token":"<access>"}` y la respuesta es `{"evento":"auth.ok"}`. No va en
  la URL. Si la URL trae `token`, o el primer mensaje no valida en 5 segundos, el servidor
  acepta el handshake y cierra con `4001`: no usa el query string como credencial. Un
  socket ya abierto cierra con `4001` cuando el access vence o su `jti` queda revocado.

## Push de Firebase Cloud Messaging (HU-25)

Según el documento de arquitectura, el padre recibe el aviso de retiro por WebSocket
si tiene la app abierta, y por **push de FCM** si no (celular bloqueado, app cerrada).
El proyecto de Firebase todavía no existe (tarea de equipo, pendiente de credenciales
reales): sin `FCM_CREDENTIALS_PATH` configurado en el `.env`, `core/fcm.py` simplemente
no envía nada y lo registra en el log — igual que el resto del servicio se comporta sin
Redis/RabbitMQ reales. En cuanto exista el proyecto de Firebase, solo hay que apuntar
esa variable al archivo de credenciales (service account JSON) y empieza a funcionar,
sin tocar código.

## Sanitización y retención (documento de arquitectura, sección 3.4)

- **Cuerpo sanitizado:** `titulo`/`mensaje` de `Notificacion` y `contenido` de `MensajeChat`
  pasan por `strip_tags()` antes de guardarse (RS-23, XSS) — ver `core/services._sanitizar`.
- **Retención controlada:** `python manage.py purgar_mensajes_chat` borra los mensajes de
  chat con más de 90 días (configurable con `--dias`). Pensado para un cron diario del
  equipo; por ahora se corre a mano.

## Eventos de RabbitMQ que consume

- `notificaciones.eventos` — eventos de dominio de otros servicios (p. ej. `retiro.confirmado`
  de ms-retiros) que deben convertirse en una notificación. Comando:
  `python manage.py consumir_notificaciones`.
- `alertas.actividad_sospechosa` — alertas de HU-36, publicadas por `ms-auditoria`, que se
  reenvían en vivo a los administradores conectados (HU-27). Comando:
  `python manage.py consumir_alertas`.

## Estado de entrega de mensajes (documento de arquitectura, sección 3.4)

Cada `MensajeChat` sabe quién lo ha leído (`LecturaMensajeChat`, una fila por lector; si no
hay fila, para ese participante el mensaje sigue "entregado, no leído"). El autor no
necesita marcarlo. Se consulta vía el campo `leido_por` del serializer, se marca por REST
(`POST /api/v1/chat/mensajes/<id>/leido/`) o por WebSocket (`{"evento": "chat.leer",
"mensaje_id": ...}`), y se avisa en vivo a la sala con el evento `chat.leido`.

## Correr en local (sin Docker)

```bash
cp .env.example .env     # y ajustar DB_HOST/JWT_PUBLIC_KEY_PATH para tu máquina
export PYTHONPATH="<ruta a la raíz del repo>"   # necesario para que Python encuentre shared/
python manage.py migrate
python manage.py consumir_notificaciones   # terminal aparte: eventos de dominio -> notificación
python manage.py consumir_alertas          # terminal aparte: alertas de ms-auditoria -> admins
daphne config.asgi:application             # sirve HTTP y WebSocket (manage.py runserver no sirve WS)
```

## Pruebas

```bash
export PYTHONPATH="<ruta a la raíz del repo>"
python -m pytest
```

Corren contra SQLite en memoria, un `CHANNEL_LAYERS` en memoria y un Redis falso
(`tests/conftest.py`) — no necesitan SQL Server, Redis, RabbitMQ ni Firebase reales.
Cubren la creación/emisión de notificaciones, el marcado de leídas, el push de FCM
(con y sin dispositivo registrado), la sanitización de texto, la purga por retención,
las salas de chat (general y privada, con y sin acceso), los contactos, y el consumer
de WebSocket (conexión, autorización, presencia, chat en vivo y aislamiento entre
usuarios/instituciones).

## Pendiente (equipo, no individual)

Agregar este servicio a `docker-compose.yml` (raíz del repo) y su base/login en
`sql-init/init-databases.sql`, coordinando la integración con la configuración común de
infraestructura y el traspaso de chat a `ms-chat`.
