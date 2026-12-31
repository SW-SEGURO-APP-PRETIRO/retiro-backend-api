# ms-notificaciones

Microservicio de notificaciones (HU-25, HU-26, HU-27 del backlog de seguridad), parte de la
arquitectura objetivo de nueve microservicios de `retiro-backend-api`. Base de datos propia:
`db_notificaciones`.

Dos tablas: `Notificacion` y `DispositivoFCM`. El chat y la presencia están en
[`ms-chat`](../ms-chat/README.md) desde BE-4.6 (#43).

## Endpoints

- `GET /health` — sin autenticación, para checks de infraestructura.
- `GET /api/v1/notificaciones/` — historial del usuario autenticado, paginado (HU-26).
- `POST /api/v1/notificaciones/<id>/leida/` — marca una notificación propia como leída (HU-26).
- `POST /api/v1/notificaciones/leidas/` — marca todo el historial propio como leído (HU-26).
- `POST/DELETE /api/v1/notificaciones/dispositivos-fcm/` — registra o elimina el token de FCM
  del dispositivo (push de retiro, HU-25).
- `WS /ws/notificaciones/` — notificaciones en vivo (HU-25) y alertas de actividad
  sospechosa a administradores (HU-27). El contrato de los clientes está en
  `contracts/jwt.md`: el access va en el primer mensaje JSON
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

## Sanitización (documento de arquitectura, sección 3.4)

`titulo` y `mensaje` de `Notificacion` pasan por `strip_tags()` antes de guardarse (RS-23,
XSS): ver `core/services._sanitizar`.

## Eventos de RabbitMQ que consume

- `notificaciones.eventos` — eventos de dominio de otros servicios (p. ej. `retiro.confirmado`
  de ms-retiros) que deben convertirse en una notificación. Comando:
  `python manage.py consumir_notificaciones`.
- `alertas.actividad_sospechosa` — alertas de HU-36, publicadas por `ms-auditoria`, que se
  reenvían en vivo a los administradores conectados (HU-27). Comando:
  `python manage.py consumir_alertas`.

## Tablas antiguas del chat

La migración `0005_quita_chat` dejó de usar `core_salachat`, `core_salaparticipante`,
`core_mensajechat` y `core_lecturamensajechat`. El equipo confirmó en el issue #44 que
ya eran datos huérfanos (sin purga, sin código que los lea) una vez que `ms-chat` quedó
en uso; la migración `0006_borra_tablas_viejas_del_chat` las borra de la base.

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
(con y sin dispositivo registrado), la sanitización de texto y el consumer de WebSocket
(conexión, autorización y aislamiento entre usuarios).
