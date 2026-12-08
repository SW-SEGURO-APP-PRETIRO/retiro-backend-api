# ms-notificaciones

Microservicio de notificaciones, chat y presencia (HU-25, HU-26, HU-27, HU-28 del backlog
de seguridad; el chat de salas es, además, requisito del bimestre de Aplicaciones Web
Avanzadas — ya estaba implementado en el monolito, se portó aquí). Parte de la arquitectura
de 5 microservicios de `retiro-backend-api`. Base de datos propia: `db_notificaciones`.

Es el único de los 5 servicios que expone **WebSocket** (Django Channels), además de REST.

**Importante sobre el chat:** en el monolito, el chat podía mostrar nombres y roles porque
`Usuario` e `Institucion` vivían en la misma base. Aquí `ms-notificaciones` **no tiene acceso**
a esas tablas (viven en `ms-auth`/`ms-cuentas`, que todavía no existen), así que todo el chat
trabaja solo con ids (`autor_id`, `destinatario_id`, `usuario_id`) — el frontend ya tiene el
directorio de usuarios cargado (de ms-cuentas) y resuelve esos ids a nombres del lado cliente.

## Endpoints

- `GET /health` — sin autenticación, para checks de infraestructura.
- `GET /api/v1/notificaciones/` — historial del usuario autenticado, paginado (HU-26).
- `POST /api/v1/notificaciones/<id>/leida/` — marca una notificación propia como leída (HU-26).
- `POST /api/v1/notificaciones/leidas/` — marca todo el historial propio como leído (HU-26).
- `GET/POST /api/v1/chat/salas/` — listar mis salas generales / iniciar una conversación privada.
- `GET/POST /api/v1/chat/salas/general/` — atajo a la sala general (`?institucion_id=`).
- `GET/POST /api/v1/chat/salas/<id>/mensajes/` — mensajes de una sala específica (general o privada).
- `GET /api/v1/chat/contactos/` — ids de usuarios con quienes ya comparto alguna sala.
- `GET /api/v1/chat/conectados/` — quién está en línea en mi institución (HU-28).
- `WS /ws/notificaciones/?token=<access_token>` — notificaciones en vivo (HU-25), chat en vivo,
  alertas de actividad sospechosa a administradores (HU-27) y presencia (HU-28). El JWT va en
  el query string porque el navegador no puede mandar headers en el handshake WS.

## Eventos de RabbitMQ que consume

- `notificaciones.eventos` — eventos de dominio de otros servicios (p. ej. `retiro.confirmado`
  de ms-retiros) que deben convertirse en una notificación. Comando:
  `python manage.py consumir_notificaciones`.
- `alertas.actividad_sospechosa` — alertas de HU-36, publicadas por `ms-auditoria`, que se
  reenvían en vivo a los administradores conectados (HU-27). Comando:
  `python manage.py consumir_alertas`.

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
(`tests/conftest.py`) — no necesitan SQL Server, Redis ni RabbitMQ reales. Cubren la
creación/emisión de notificaciones, el marcado de leídas, las salas de chat (general y
privada, con y sin acceso), los contactos, y el consumer de WebSocket (conexión,
autorización, presencia, chat en vivo y aislamiento entre usuarios/instituciones).

## Pendiente (equipo, no individual)

Agregar este servicio a `docker-compose.yml` (raíz del repo) y su base/login en
`sql-init/init-databases.sql` — se hace junto con `ms-auth` y `ms-cuentas` cuando los 3
servicios de la primera ola ya respondan en sus puertos.
