# Contrato de JWT entre servicios

Este documento es la referencia única para cómo se emite y se valida el JWT en los nueve microservicios de la arquitectura. Nadie improvisa claims nuevos sin actualizar esto primero.

## Quién emite, quién valida

- **`ms-auth`** es el único servicio que firma tokens. Guarda la **llave privada** (nunca sale de `ms-auth`, va en su `.env`, nunca en el repo).
- Los otros ocho servicios solo **validan** con la **llave pública**, que sí vive en el repo porque es pública: [`contracts/jwt_public.pem`](./jwt_public.pem) (la genera `ms-auth` y la commitea aquí cuando esté lista). La validación la hace la misma librería compartida `shared/jwt_auth.py` — no se reimplementa por servicio.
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
  "perfil_id": "45",
  "rol": "ADMIN_ESCOLAR",
  "institucion_id": 7,
  "token_type": "access",
  "jti": "a1b2c3d4-...",
  "iat": 1733600000,
  "exp": 1733600900
}
```

- `sub`: id del usuario (string), siempre.
- `perfil_id`: id del perfil civil. Va en el `access`. El `refresh` no lo necesita para operar, pero puede repetirlo.
- `rol`: uno de `ADMIN_SISTEMA`, `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`. Lista cerrada (RS-18) — un servicio que reciba un rol fuera de esta lista rechaza el token.
- `institucion_id`: entero, o `null` si es `ADMIN_SISTEMA` (no pertenece a ningún colegio).
- `jti`: id único del token. Sirve para el deny-list de revocación (ver abajo).
- `exp`/`iat`: estándar de JWT, en segundos Unix.

El `refresh` token lleva los mismos claims más `"token_type": "refresh"`, y **nada más** — `ms-auth` es el único que lo lee, así que no necesita `rol` ni `institucion_id` para nada (igual se incluyen, por si acaso).

## Dónde va el token

- HTTP: header `Authorization: Bearer <access_token>`. Nunca en cookie, nunca en la URL.
- WebSocket (`ms-notificaciones` y `ms-chat`): el token no va en la URL ni en el handshake. El cliente lo envía en el primer mensaje JSON. Si ese mensaje no llega y no valida en 5 segundos, el servidor cierra con `4001`. Un mensaje posterior ya va sobre la conexión autenticada.

## Revocación inmediata (RS-17)

Como el JWT es *stateless*, no hay forma de "borrarlo" antes de que expire por sí solo. Para los casos donde hace falta cortar el acceso **ya** (cuenta bloqueada, institución suspendida, cuidador revocado):

1. `ms-auth` mantiene en Redis un set `jti_revocados` con TTL igual al tiempo que le falte al token para expirar (como el `access` dura solo 15 min, el set nunca crece mucho).
2. Cada servicio, al validar un token (vía `shared/jwt_auth.py`), además de la firma y el `exp`, pregunta a Redis si ese `jti` está en `jti_revocados`. Si está, rechaza con 401 aunque la firma sea válida.
3. Cuando se bloquea una cuenta o se suspende una institución, `ms-auth` mete en ese set el `jti` de cualquier `access` token vigente de esa cuenta (o, más simple para el alcance de este bimestre: todos los `jti` emitidos a ese `sub` en los últimos 15 minutos).

## Reautenticación en acciones delicadas (RS-06)

Para endpoints marcados como sensibles no basta el `access` token normal. `ms-auth` expone `POST /api/v1/auth/reautenticar/`, que exige la contraseña y el TOTP vigente. Si ambos son válidos, emite un `access` con `step_up: true`.

La marca dura 5 minutos desde esa prueba y no se renueva cuando la acción termina. Otra acción sensible dentro de esos 5 minutos reutiliza la misma marca. El servicio exige `step_up: true` sin expirar; si falta, responde 403.

Mostrar el QR del día, escanear y confirmar la entrega no piden esta reautenticación. El guardia y el cuidador fijo no tienen `step_up` distinto del 2FA del login.

## Qué cambia si esto se actualiza

Cualquier cambio a este contrato (un claim nuevo, un cambio de algoritmo o el tiempo de vida) se coordina entre los responsables de `ms-auth`, los demás servicios backend y los clientes afectados antes de integrarlo.
