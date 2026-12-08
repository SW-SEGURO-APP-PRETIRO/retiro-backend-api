# Contrato de JWT entre servicios

Este documento es la referencia única para cómo se emite y se valida el JWT en los 5 microservicios (`ms-auth`, `ms-cuentas`, `ms-retiros`, `ms-notificaciones`, `ms-auditoria`). Nadie improvisa claims nuevos sin actualizar esto primero.

## Quién emite, quién valida

- **`ms-auth`** es el único servicio que firma tokens. Guarda la **llave privada** (nunca sale de `ms-auth`, va en su `.env`, nunca en el repo).
- Los otros 4 servicios solo **validan** con la **llave pública**, que sí vive en el repo porque es pública: [`contracts/jwt_public.pem`](./jwt_public.pem) (la genera `ms-auth` y la commitea aquí cuando esté lista). La validación la hace, en los 5, la misma librería compartida `shared/jwt_auth.py` — no se reimplementa por servicio.
- Algoritmo: **RS256** (asimétrico). Nunca HS256 — con HS256 cualquier servicio que valida también podría firmar, y no queremos que `ms-retiros` pueda emitir tokens como si fuera `ms-auth`.

## Dos tokens, no uno

| Token | Vida | Para qué |
| --- | --- | --- |
| `access` | 15 minutos | Va en cada petición. Vive poco a propósito: si se filtra, el daño dura poco (RS-16). |
| `refresh` | 7 días | Solo se usa contra `POST /api/ms-auth/auth/refresh` para pedir un `access` nuevo. Nunca se manda a otro servicio. |

## Claims del `access` token

```json
{
  "sub": "123",
  "rol": "ADMIN_ESCOLAR",
  "institucion_id": 7,
  "token_type": "access",
  "jti": "a1b2c3d4-...",
  "iat": 1733600000,
  "exp": 1733600900
}
```

- `sub`: id del usuario (string), siempre.
- `rol`: uno de `ADMIN_SISTEMA`, `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`. Lista cerrada (RS-18) — un servicio que reciba un rol fuera de esta lista rechaza el token.
- `institucion_id`: entero, o `null` si es `ADMIN_SISTEMA` (no pertenece a ningún colegio).
- `jti`: id único del token. Sirve para el deny-list de revocación (ver abajo).
- `exp`/`iat`: estándar de JWT, en segundos Unix.

El `refresh` token lleva los mismos claims más `"token_type": "refresh"`, y **nada más** — `ms-auth` es el único que lo lee, así que no necesita `rol` ni `institucion_id` para nada (igual se incluyen, por si acaso).

## Dónde va el token

- HTTP: header `Authorization: Bearer <access_token>`. Nunca en cookie, nunca en la URL.
- WebSocket (`ms-notificaciones`): el navegador no puede mandar headers custom en el handshake, así que va como query string: `wss://.../ws/notificaciones?token=<access_token>`. El servidor lo valida igual que en HTTP, antes de aceptar la conexión.

## Revocación inmediata (RS-17)

Como el JWT es *stateless*, no hay forma de "borrarlo" antes de que expire por sí solo. Para los casos donde hace falta cortar el acceso **ya** (cuenta bloqueada, institución suspendida, cuidador revocado):

1. `ms-auth` mantiene en Redis un set `jti_revocados` con TTL igual al tiempo que le falte al token para expirar (como el `access` dura solo 15 min, el set nunca crece mucho).
2. Cada servicio, al validar un token (vía `shared/jwt_auth.py`), además de la firma y el `exp`, pregunta a Redis si ese `jti` está en `jti_revocados`. Si está, rechaza con 401 aunque la firma sea válida.
3. Cuando se bloquea una cuenta o se suspende una institución, `ms-auth` mete en ese set el `jti` de cualquier `access` token vigente de esa cuenta (o, más simple para el alcance de este bimestre: todos los `jti` emitidos a ese `sub` en los últimos 15 minutos).

## Reautenticación en acciones delicadas (RS-06)

Para endpoints marcados como sensibles (aprobar cuidador, suspender institución, etc.), no basta el `access` token normal. `ms-auth` expone `POST /api/ms-auth/auth/reautenticar` que pide la contraseña otra vez y devuelve un claim adicional de corta vida:

```json
{ "step_up": true, "exp": 1733600300 }
```

(expira en 5 minutos). El servicio que ejecuta la acción sensible exige que el token traiga `step_up: true` y no haya expirado ese campo — si no, responde 403 pidiendo reautenticación.

## Qué cambia si esto se actualiza

Cualquier cambio a este contrato (un claim nuevo, un cambio de algoritmo, el tiempo de vida) se discute entre los 3 de backend antes de tocarlo, porque rompe a los otros 3 servicios en silencio si no se avisa.
