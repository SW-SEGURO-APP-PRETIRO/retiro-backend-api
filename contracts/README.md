# Contratos congelados M0 (`INT-2.1`, `#51`)

Fuente única de integración para **`retiro-admin-web`** y **`retiro-mobile-app`**. Ningún cliente debe inventar rutas, payloads ni eventos fuera de este directorio.

## 1. Contratos OpenAPI publicados (9 servicios)

Todas las peticiones de clientes entran exclusivamente por el gateway Caddy (`https://<host>`), nunca directo a los contenedores. Las rutas `/api/v1/*/internos/*`, `/metrics` y `/schema/` están bloqueadas en el perímetro.

| Servicio | Contrato OpenAPI | Prefijo en Gateway | Salud vía Gateway | Dueño |
|---|---|---|---|---|
| `ms-auth` | [`auth.openapi.json`](auth.openapi.json) | `/api/v1/auth/*` | `/api/v1/auth/health` | `@alison2704` |
| `ms-identidades` | [`openapi-ms-identidades.yaml`](openapi-ms-identidades.yaml) | `/api/v1/identidades/*` | `/api/v1/identidades/health` | `@Claudio-Oumar` |
| `ms-instituciones` | [`openapi-ms-instituciones.yaml`](openapi-ms-instituciones.yaml) | `/api/v1/instituciones/*` | `/api/v1/instituciones/health` | `@A-PerfectStranger` |
| `ms-estudiantes` | [`openapi-ms-estudiantes.yaml`](openapi-ms-estudiantes.yaml) | `/api/v1/estudiantes/*` | `/api/v1/estudiantes/health` | `@A-PerfectStranger` |
| `ms-cuidadores` | [`openapi-ms-cuidadores.yaml`](openapi-ms-cuidadores.yaml) | `/api/v1/cuidadores/*` | `/api/v1/cuidadores/health` | `@Claudio-Oumar` |
| `ms-retiros` | [`openapi-ms-retiros.yaml`](openapi-ms-retiros.yaml) | `/api/v1/retiros/*` | `/api/v1/retiros/health` | `@alison2704` |
| `ms-notificaciones` | [`openapi-ms-notificaciones.yaml`](openapi-ms-notificaciones.yaml) | `/api/v1/notificaciones/*` | `/api/v1/notificaciones/health` | `@EveRocha11` |
| `ms-chat` | [`openapi-ms-chat.yaml`](openapi-ms-chat.yaml) | `/api/v1/chat/*` | `/api/v1/chat/health` | `@GenesisDaena` |
| `ms-auditoria` | [`openapi-ms-auditoria.yaml`](openapi-ms-auditoria.yaml) | `/api/v1/auditoria/*` | `/api/v1/auditoria/health` | `@EveRocha11` |

## 2. Contrato JWT RS256

Especificación completa en [`jwt.md`](jwt.md) y constantes canónicas en [`shared/jwt_plazos.py`](../shared/jwt_plazos.py):

- **Emisor único:** `ms-auth` (llave privada RS256). Los otros 8 servicios solo validan con llave pública (`shared/jwt_auth.py`).
- **Claims cerrados:** `sub`, `perfil_id`, `rol`, `institucion_id`, `token_type`, `jti`, `iat`, `exp`, `step_up`.
- **Roles cerrados:** `ADMIN_SISTEMA`, `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`.
- **Duraciones:** `access` 15 min (`900 s`), `step_up` 5 min (`300 s`, sin renovación al uso), `refresh` 7 días (`604800 s`).

## 3. Contrato WebSocket seguro (WSS)

Rutas a través de Caddy: **`wss://<host>/ws/notificaciones/`** (`ms-notificaciones`) y **`wss://<host>/ws/chat/`** (`ms-chat`).

- El token **nunca** viaja en la URL ni en query string (si llega `?token=...`, el servidor cierra con `4001`).
- Primer mensaje JSON obligatorio dentro de **5 segundos**:
  ```json
  {"evento": "auth", "token": "<access>"}
  ```
- Respuesta de éxito: `{"evento": "auth.ok"}`.
- Cierre por falta de autenticación, token vencido, revocado o inválido: **`4001`**. Rol no permitido en chat: **`4003`**.

## 4. Contrato de eventos RabbitMQ (`BE-4.4`)

Definición canónica en [`shared/event_bus.py`](../shared/event_bus.py):

- **Colas:** `audit.events`, `notificaciones.eventos`, `alertas.actividad_sospechosa`, `auth.revocaciones`, `retiros.revocaciones`.
- **Envoltura y resiliencia:** `version: "1.0"`, `event_id` único (idempotencia en consumidores), hasta `3` reintentos y cola de mensajes fallidos `<cola>.dlq`.
- **Catálogo mínimo garantizado:** `auth.login`, `auth.bloqueo`, `auth.totp_invalido`, `auth.recuperacion`, `institucion.estado`, `autorizacion.revocada`, `cuenta.bloqueada`, `membresia.desactivada`, `retiro.confirmado`, `pase.emitido`, `qr.firma_invalida`.

## 5. Regla ante cambios incompatibles

1. El pipeline `.github/workflows/ci.yml` ejecuta `oasdiff breaking --fail-on ERR` sobre `contracts/` y compara cada `openapi-ms-*.yaml` contra el código del servicio.
2. Ningún cambio incompatible en OpenAPI, `jwt.md`, WSS o eventos entra a `main` sin revisión explícita del dueño del microservicio backend y de los clientes afectados (`@ChristianPuchaicela` en `retiro-admin-web` y/o `@estebanda2k1` en `retiro-mobile-app`).
