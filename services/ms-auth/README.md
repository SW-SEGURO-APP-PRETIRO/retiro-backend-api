# ms-auth

Credenciales, segundo factor y emisión de JWT RS256. Base: `db_auth`. El contrato es [`auth.openapi.json`](../../contracts/auth.openapi.json) y [`jwt.md`](../../contracts/jwt.md).

## Qué hace hoy

| Ruta (`/api/v1/auth/`) | Para qué |
|---|---|
| `ingresar/` | Clave y TOTP. Devuelve tokens, o un ticket si falta cambiar la clave o enrolar. |
| `cambiar-contrasena-temporal/`, `enrolar-totp/`, `confirmar-enrolamiento/` | Primer ingreso. |
| `solicitar-recuperacion/`, `confirmar-recuperacion/` | Token de un solo uso por correo, 15 minutos. |

Para otros servicios, con `X-Internal-Service-Token` y sin pasar por el gateway:

| Ruta (`/api/v1/auth/internos/`) | Cuerpo | Para qué |
|---|---|---|
| `postulantes/` | Datos y `password_hash` | `ms-instituciones` registra al primer administrador. Devuelve `usuario_id`. |
| `postulantes/<institucion_id>/activar/`, `desactivar/` y `compensar/` | `institucion_id`, `usuario_id` | Aprobar, deshacer la aprobación o borrar la cuenta. |
| `cuentas/` | `correo` | Crea una cuenta `PENDIENTE`. Devuelve `usuario_id`; 409 si el correo ya se usa. |
| `cuentas/<usuario_id>/activar/` | `{}` | Envía la clave temporal y activa. Si la clave venció, envía otra. |

Orden para dar de alta a un padre, guardia o cuidador fijo: `cuentas/`, guardar perfil y membresía en `ms-identidades`, y al final `activar/`. Así nadie recibe una clave de una cuenta incompleta.

## Crear un administrador del sistema

Solo con este comando, dentro del servidor. Ninguna ruta HTTP puede hacerlo.

```bash
docker compose exec ms-auth python manage.py crear_admin_sistema --correo admin@example.com --cedula 1710034065 --nombres Ana --apellidos Paz
```

Envía una clave temporal al correo y no la muestra en pantalla. Si falla a medias, se puede repetir. No asciende una cuenta que ya existe. Necesita `ms-identidades` en marcha y un servidor de correo configurado.

## Qué falta

- **BE-1.3:** `refresh/`, `cerrar-sesion/`, `reautenticar/` y la revocación de `jti`. Hasta entonces, recuperar la clave no cierra las sesiones abiertas.
- **Auditoría:** ingresos fallidos y bloqueos todavía no se publican.
- **Gateway:** sus rutas no están publicadas (#47).

## De qué depende

- **`ms-identidades`:** da el rol y el plantel (`cuentas/identidades.py`). Si no responde, 503 al ingresar con una cuenta enrolada, al cambiar una clave y al registrar un postulante.
- **`ms-instituciones`:** da el nombre del colegio (`cuentas/instituciones.py`). Si no responde, el cambio de clave da 503 en vez de aceptar una clave sin comprobar.
- **Correo:** en `docker-compose.yml` es el único microservicio que también está en la red `edge`, porque `backend_internal` no tiene salida a internet. Sin `EMAIL_HOST` no se envía nada y las altas responden 503.

## Decisiones de seguridad

- **Bloqueo:** 3 fallos seguidos de clave o TOTP bloquean 15 minutos. La fila se bloquea en la base, así que los intentos simultáneos cuentan todos. Con un correo inexistente no hay nada que bloquear y la respuesta es la misma.
- **Respuesta única:** todo ingreso fallido devuelve el mismo 401, y se calcula un hash aunque la cuenta no exista.
- **TOTP de un solo uso:** `totp_ultimo_paso` guarda el último paso aceptado. Quien acaba de usar un código espera al siguiente (hasta 30 s).
- **Tickets y tokens:** solo se guarda su SHA-256.
- **Correo:** siempre con TLS. El enlace lleva el token tras `#`, que el navegador no envía al servidor. Hay un máximo de 3 correos por cuenta cada 15 minutos.
- **Clave temporal:** 16 caracteres de `secrets`, 72 horas. No sale en ninguna respuesta ni en los registros.
- **Un rol por cuenta:** quien necesite dos usa dos cuentas, con correos distintos. Una cuenta con dos membresías activas no ingresa.
- **Postulantes:** `institucion_postulada_id` ata la cuenta a su plantel. Se compensa por plantel y no por correo, porque el correo que choca puede ser de otra persona.
- **Política de claves:** `shared/contrasenas.py`, la misma que usa `ms-instituciones`.

## Pruebas

```bash
cd services/ms-auth
python -m pytest
```
