# Contrato de JWT entre servicios

Este documento es la referencia única para cómo se emite y se valida el JWT en los nueve microservicios. Nadie agrega un claim nuevo sin actualizar esto y [`auth.openapi.json`](./auth.openapi.json) en el mismo cambio.

El prefijo HTTP de autenticación es `/api/v1/auth/`. El monolito de referencia usa `/api/v1/autenticacion/` y sesiones de Django: eso no es este contrato.

## Quién emite, quién valida

- **`ms-auth`** es el único servicio que firma tokens. Lo hace con la llave privada RS256.
- Los otros ocho servicios solo validan. Usan la llave pública y la librería `shared/jwt_auth.py`. No reimplementan la validación ni llaman a `ms-auth` en cada request.
- Algoritmo: **RS256**. Se rechaza `none` y `HS256`. Con HS256 cualquier servicio que valida también podría firmar.

## Dónde viven las llaves

Ninguna llave se commitea. `.gitignore` cubre `.env`, `.env.*` (salvo `.env.example`), `shared/keys/` y `*.pem`.

| Llave | Quién la monta | Variable | Dónde no va |
| --- | --- | --- | --- |
| Privada | Solo el contenedor de `ms-auth`, por secreto o volumen de lectura | `JWT_PRIVATE_KEY_PATH` | Repo, imagen, base de datos, logs, clientes |
| Pública | Cada servicio que valida, por secreto o volumen de solo lectura | `JWT_PUBLIC_KEY_PATH`. El proceso la carga en el setting `JWT_PUBLIC_KEY`. No hay un segundo origen. | Repo. No hace falta para firmar |

`.env.example` solo trae la ruta, nunca el PEM. Un ejemplo de desarrollo se genera fuera del árbol y se monta en `shared/keys/`, que ya está ignorado. Solo `ms-auth` firma y lee `JWT_PRIVATE_KEY_PATH`.

## Dos tokens, no uno

| Token | `token_type` | Vida | Segundos (`exp - iat`) | Para qué |
| --- | --- | --- | --- | --- |
| Access | `access` | 15 minutos | 900 | Va en cada petición HTTP. |
| Access con `step_up: true` | `access` | 5 minutos | 300 | Solo lo devuelve `POST /api/v1/auth/reautenticar/`. |
| Refresh | `refresh` | 7 días | 604800 | Lo acepta `ms-auth` en `POST /api/v1/auth/refresh/` y en el cuerpo de `POST /api/v1/auth/cerrar-sesion/`. Ningún otro servicio lo valida. |

El refresh no se rota en cada uso: sigue valiendo hasta su propio `exp` o hasta que `cerrar-sesion` (o un bloqueo) revoca su `jti`. Pedir un access nuevo no arrastra `step_up` y vuelve a consultar el rol y el plantel. Cerrar sesión revoca el refresh y todos los access que salieron de él, también el de reautenticación.

El ticket de cambio no es un tercer token. Lo devuelve `ingresar` cuando la clave es correcta y todavía no se puede emitir JWT, porque la clave es temporal o porque el TOTP no está enrolado. Es opaco, de un solo uso, dura 900 segundos y no se acepta como Bearer. Si la clave es temporal, `requiere_cambio_contrasena` y `requiere_enrolamiento` vienen los dos en true y el ticket solo lo acepta `POST /api/v1/auth/cambiar-contrasena-temporal/`. Esa llamada guarda la clave nueva y muestra el secreto una sola vez, pero deja `totp_activo` en falso. El primer administrador escolar no cambia la contraseña que ya eligió en el formulario: al aprobarse, el ingreso trae `requiere_cambio_contrasena: false` y `requiere_enrolamiento: true`, y ese ticket solo lo acepta `POST /api/v1/auth/enrolar-totp/`. En los dos casos el secreto se confirma con `POST /api/v1/auth/confirmar-enrolamiento/` y un código válido; recién ahí `totp_activo` pasa a verdadero. Un código malo no consume el ticket de confirmación. No se valida con `shared/jwt_auth.py`. Una cuenta `PENDIENTE` no recibe access, refresh ni ticket.

## Claims

El access y el refresh llevan el mismo conjunto. No hay claims extra.

```json
{
  "sub": "123",
  "perfil_id": "45",
  "rol": "ADMIN_ESCOLAR",
  "institucion_id": 7,
  "token_type": "access",
  "jti": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "iat": 1733600000,
  "exp": 1733600900,
  "step_up": false
}
```

Un access de reautenticación, emitido en ese mismo `iat`, queda así:

```json
{
  "sub": "123",
  "perfil_id": "45",
  "rol": "ADMIN_ESCOLAR",
  "institucion_id": 7,
  "token_type": "access",
  "jti": "b2c3d4e5-f6a7-8901-bcde-f12345678901",
  "iat": 1733600000,
  "exp": 1733600300,
  "step_up": true
}
```

- `sub`: `usuario_id`, string, siempre.
- `perfil_id`: id del perfil civil, string, siempre. Va también en el refresh.
- `rol`: uno de `ADMIN_SISTEMA`, `ADMIN_ESCOLAR`, `PADRE`, `GUARDIA`, `CUIDADOR_FIJO`. Lista cerrada. Otro valor invalida el token. Cada cuenta tiene un solo rol: con dos membresías activas no recibe token. `ADMIN_SISTEMA` sale de `db_auth` y no le afectan las membresías; los demás, de la membresía en `ms-identidades`.
- `institucion_id`: entero, o `null` solo si el rol es `ADMIN_SISTEMA`. Los otros cuatro roles traen el id del plantel. El cuerpo de una petición no puede sustituir este valor.
- `token_type`: `access` o `refresh`.
- `jti`: id único del token. Sirve para la clave Redis `jti_revocado:<jti>`.
- `iat` y `exp`: segundos Unix. Sin holgura de reloj: si `exp` ya pasó, o si `iat` es posterior al reloj del servicio, el token no sirve.
- `step_up`: booleano, siempre presente. En el refresh es `false`. Un refresh con `step_up: true` es inválido. En el access normal es `false`. En el access de reautenticación es `true` y `exp - iat` es 300, no 900.

Los identificadores del cuerpo (`usuario_id`, `rol`, `institucion_id`) no pisan los claims.

## Dónde va el token

- HTTP: header `Authorization: Bearer <access>`. No va en cookie ni en la URL. Un refresh en ese header se rechaza.
- WebSocket (`ms-notificaciones`, `ms-chat` y cualquier WSS nuevo): el token no va en la URL, ni en el query string, ni en el handshake. El servidor acepta el socket y espera el primer mensaje JSON, como máximo 5 segundos:

```json
{"evento": "auth", "token": "<access>"}
```

Esos 5 segundos incluyen la validación del access. Si la firma, el `exp`, el `iat`, el `token_type: access`, el rol, el `jti`, la vida (`exp - iat` de 900, o 300 si `step_up` es true) y un `step_up` booleano son válidos, responde y solo después une el socket a los grupos de la aplicación:

```json
{"evento": "auth.ok"}
```

Si el mensaje no llega, no es ese JSON, trae un refresh, el access no valida o la URL trae `token` en el query string, el servidor cierra con `4001`. No usa ese query string como credencial. Cuando la URL trae `token`, igual acepta el handshake y cierra enseguida: si cierra antes de aceptar, el navegador ve `1006` y no `4001`.

Un socket ya abierto se cierra al llegar el `exp` del access, aunque el cliente no mande nada. Si el `jti` queda revocado, se cierra en el siguiente mensaje del cliente o en el siguiente evento que se le iba a entregar, también con `4001`.

## Revocación inmediata

El JWT no se puede borrar antes de `exp`. Para cortar el acceso ya (cuenta bloqueada, institución suspendida, cierre de sesión):

1. `ms-auth` escribe una clave Redis `jti_revocado:<jti>` con `EX` igual al tiempo que le queda al token. Un set no sirve: Redis no pone un TTL distinto en cada miembro.
2. `shared/jwt_auth.py` comprueba la firma, el `exp` y esa clave. Si existe, responde 401 aunque la firma sea válida. El header es `WWW-Authenticate: Bearer`; sin él, DRF devolvería 403.
3. Bloquear una cuenta escribe la clave de cada `jti` de access y refresh emitido a ese `sub` que siga vigente (como máximo, los de los últimos 15 minutos para el access y los de los últimos 7 días para el refresh). `ms-auth` los tiene anotados en Redis, en `sesiones:<sub>`, con el plantel de cada uno.
4. Recuperar la contraseña revoca lo mismo. En cambio, el bloqueo de 15 minutos por fallar el ingreso no revoca nada: si lo hiciera, cualquiera que sepa el correo podría cerrarle la sesión a su dueño.
5. Suspender un plantel y dar de baja una membresía llegan por la cola `auth.revocaciones`. El proceso `consumir_revocaciones` de `ms-auth` hace lo del punto 1 con los tokens de ese plantel, o de esa cuenta en ese plantel.
6. Mientras el plantel esté en `instituciones_suspendidas` (Redis, lo escribe `ms-instituciones`), `ms-auth` no emite ningún token para él. El ingreso responde `AUTENTICACION_FALLIDA`; renovar y reautenticar, `TOKEN_INVALIDO`. Si Redis no responde, 503. `ADMIN_SISTEMA` no tiene plantel y no le afecta.
7. Un refresh sin plantel anotado (emitido antes de este cambio) no se renueva: responde `TOKEN_INVALIDO` y hay que ingresar otra vez.

## Reautenticación

`POST /api/v1/auth/reautenticar/` exige el access vigente, la contraseña y el TOTP. Si los dos factores cierran, emite otro access con `step_up: true` y vida de 5 minutos. El access anterior sigue valiendo, con `step_up: false`, hasta su propio `exp`. El refresh no cambia. Tres `REAUTENTICACION_FALLIDA` seguidas de la misma cuenta bloquean solo ese endpoint 15 minutos. No suman al contador del ingreso y la respuesta no dice si falló la contraseña, el TOTP o el bloqueo.

La marca no se renueva al completar la acción. Otra acción sensible dentro de esos 5 minutos reutiliza el mismo access. El servicio exige `step_up: true` y un `exp` que no haya pasado; si falta, responde 403.

Mostrar el QR del día, escanear y confirmar la entrega no piden esta reautenticación.

## Qué cambia si esto se actualiza

Un claim nuevo, otro algoritmo o otro tiempo de vida se acuerda con quien emite (`ms-auth`), con los servicios que validan y con los clientes afectados antes de integrarlo. El OpenAPI de [`auth.openapi.json`](./auth.openapi.json) se actualiza en el mismo cambio.
