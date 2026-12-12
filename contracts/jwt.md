# Contrato de JWT entre servicios

Este documento es la referencia única para cómo se emite y se valida el JWT en los nueve microservicios de la arquitectura. Nadie improvisa claims nuevos sin actualizar esto primero.

> **Estado:** contrato objetivo; `ms-auth` aún no está implementado y las rutas `/api/v1/auth/*` mostradas aquí aún no están publicadas. `ms-notificaciones` ya valida el JWT de WSS en el primer mensaje de aplicación, sin incluirlo en la URL.

## Quién emite, quién valida

- **`ms-auth`** es el único servicio que firma tokens. Guarda la **llave privada** (nunca sale de `ms-auth`; se inyecta por variable de entorno o secreto montado de solo lectura, nunca en el repo).
- Los otros ocho servicios solo **validan** con la **llave pública**, que tampoco se versiona con credenciales locales ni rompe `.gitignore`: en desarrollo local y contenedores se monta como secreto/volumen de solo lectura (por defecto `/app/shared/keys/jwt_public.pem` vía `JWT_PUBLIC_KEY_PATH`, carpeta ignorada en `.gitignore`; en producción/orquestación puede usarse `/run/secrets/jwt_public.pem` o la variable de entorno `JWT_PUBLIC_KEY`). La validación la hace la misma librería compartida `shared/jwt_auth.py` — no se reimplementa por servicio.
- Algoritmo: **RS256** (asimétrico). Nunca HS256 — con HS256 cualquier servicio que valida también podría firmar, y no queremos que `ms-retiros` pueda emitir tokens como si fuera `ms-auth`.

## Dos tokens, no uno

| Token | Vida | Para qué |
| --- | --- | --- |
| `access` | 15 minutos | Va en cada petición. Vive poco a propósito: si se filtra, el daño dura poco (RS-16). |
| `refresh` | 7 días | Solo se usa contra `POST /api/v1/auth/refresh/` para pedir un `access` nuevo. Nunca se manda a otro servicio. |

## Claims del `access` token

```json
{
  "sub": "123",
  "perfil_id": 45,
  "rol": "ADMIN_ESCOLAR",
  "institucion_id": 7,
  "token_type": "access",
  "jti": "a1b2c3d4-...",
  "iat": 1733600000,
  "exp": 1733600900
}
```

- `sub`: id del usuario (`usuario_id` en `db_auth`, string), siempre.
- `perfil_id`: entero con el id de `PerfilPersona` en `ms-identidades`, o `null` si es `ADMIN_SISTEMA` sin perfil escolar asociado (en línea con `FIA_USB.1`).
- `rol`: uno de `ADMIN_SISTEMA`, `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`. Lista cerrada (RS-18) — un servicio que reciba un rol fuera de esta lista rechaza el token.
- `institucion_id`: entero, o `null` si es `ADMIN_SISTEMA` (no pertenece a ningún colegio).
- `jti`: id único del token. Sirve para el deny-list de revocación (ver abajo).
- `exp`/`iat`: estándar de JWT, en segundos Unix.

El `refresh` token lleva los mismos claims de identidad mínimos (`sub`, `token_type: "refresh"`, `jti`, `iat`, `exp`) y opcionalmente `rol`, `institucion_id`, `perfil_id`; `ms-auth` es el único que lo acepta.

Todas las rutas HTTP del ecosistema siguen el prefijo versionado `/api/v1/<recurso>/...` detrás del API Gateway.

## Dónde va el token

- HTTP: header `Authorization: Bearer <access_token>`. Nunca en cookie, nunca en la URL.
- WebSocket de `ms-notificaciones`: conectar a `wss://<gateway>/ws/notificaciones/` sin token en la URL. Como primer mensaje de aplicación, enviar `{"evento":"auth","access_token":"<access_token>"}`. El servidor valida firma RS256, expiración, rol, institución y revocación antes de añadir la conexión a grupos o iniciar presencia; responde `{"evento":"auth.ok"}` si es válido. Un token inválido, otro primer evento o no autenticarse en 5 segundos cierra la conexión con código `4001`. El transporte puede aceptarse antes de ese mensaje, pero no se entregan eventos ni se registra presencia antes de autenticar. No registrar el mensaje de autenticación ni el token.
- Este flujo está implementado para el endpoint transitorio de `ms-notificaciones`; `ms-chat` aún no existe. Al extraer chat, conservar este mecanismo o coordinar un cambio de contrato antes de actualizar los clientes.

## Revocación inmediata (RS-17)

Como el JWT es *stateless*, no hay forma de "borrarlo" antes de que expire por sí solo. Para los casos donde hace falta cortar el acceso **ya** (cuenta bloqueada, institución suspendida, cuidador revocado):

1. `ms-auth` mantiene en Redis un set `jti_revocados` con TTL igual al tiempo que le falte al token para expirar (como el `access` dura solo 15 min, el set nunca crece mucho).
2. Cada servicio, al validar un token (vía `shared/jwt_auth.py`), además de la firma y el `exp`, pregunta a Redis si ese `jti` está en `jti_revocados`. Si está, rechaza con 401 aunque la firma sea válida.
3. Cuando se bloquea una cuenta o se suspende una institución, `ms-auth` mete en ese set el `jti` de cualquier `access` token vigente de esa cuenta (o, más simple para el alcance de este bimestre: todos los `jti` emitidos a ese `sub` en los últimos 15 minutos).

## Reautenticación en acciones delicadas (RS-06 / FIA_UAU.6)

Para endpoints marcados como sensibles (aprobar o revocar cuidadores, suspender institución, etc.), no basta el `access` token normal. `ms-auth` expone `POST /api/v1/auth/reautenticar/` que exige **contraseña actual y código TOTP (2FA)** vigentes y emite un nuevo `access` token de corta duración (5 minutos en `exp`) con el claim adicional:

```json
{ "step_up": true, "exp": 1733600300 }
```

El servicio que ejecuta la acción sensible exige que el `access` token siga vigente (`exp`) y traiga `step_up: true` — si no, responde `403` pidiendo reautenticación.

## Qué cambia si esto se actualiza

Cualquier cambio a este contrato (un claim nuevo, un cambio de algoritmo o el tiempo de vida) se coordina entre los responsables de `ms-auth`, los demás servicios backend y los clientes afectados antes de integrarlo.
