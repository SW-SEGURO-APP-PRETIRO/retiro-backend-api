# API Gateway Caddy (`BE-5.3`, `#47`)

Caddy v2 actúa como **único punto de entrada** HTTPS/WSS del backend en `docker-compose.yml`. Todos los microservicios permanecen aislados en la red interna `backend_internal` sin puertos publicados hacia el exterior.

## Rutas perimetrales

| Prefijo | Destino interno (`backend_internal`) | Notas |
|---|---|---|
| `/api/v1/auth/*` | `ms-auth:8000` | Rate limit más estricto (`auth_zone`) |
| `/api/v1/instituciones/*` | `ms-instituciones:8000` | `api_zone` |
| `/api/v1/identidades/*` | `ms-identidades:8000` | `api_zone` |
| `/api/v1/estudiantes/*` | `ms-estudiantes:8000` | `api_zone` |
| `/api/v1/cuidadores/*` | `ms-cuidadores:8000` | `api_zone` |
| `/api/v1/retiros/*` | `ms-retiros:8000` | `api_zone` |
| `/api/v1/notificaciones/*` | `ms-notificaciones:8000` | `api_zone` |
| `/api/v1/chat/*` | `{$CHAT_UPSTREAM:ms-chat:8000}` | `api_zone` |
| `/api/v1/auditoria/*` | `ms-auditoria:8000` | `api_zone` |
| `/ws/notificaciones*` | `ms-notificaciones:8000` | WSS (`ws_zone`); JWT en el primer mensaje JSON |
| `/ws/chat*` | `{$CHAT_WS_UPSTREAM:ms-chat:8000}` | WSS (`ws_zone`); JWT en el primer mensaje JSON |
| `/health` | Respuesta directa del gateway (`200`) | `{"estado":"ok","servicio":"gateway"}` |

## Controles de seguridad

- **TLS 1.3 obligatorio:** `tls {$GATEWAY_TLS:internal} { protocols tls1.3 }`. En local usa CA interna de Caddy (`internal`); en producción definir `GATEWAY_SITE_ADDRESS=api.tudominio.com` y `GATEWAY_TLS=correo@tudominio.com` para certificados ACME automáticos.
- **Cabeceras de seguridad:** `Strict-Transport-Security` (`max-age=31536000; includeSubDomains`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, y eliminación de la cabecera `Server`.
- **Rate limiting contra DoS:** compilado con `github.com/mholt/caddy-ratelimit` (`gateway/Dockerfile`), con zonas independientes para autenticación (`30/1m`), API general (`120/1m`) y handshakes WebSocket (`30/1m`), ajustables por variables de entorno.
- **Bloqueo perimetral de rutas internas:** `/api/v1/*/internos/*` y `/metrics*` devuelven `403 Forbidden` directamente en el gateway; `/schema` y `/docs` no se exponen en el perímetro (`404`).
- **Límite de cuerpo:** `max_size 6MB` (cubre fotos de documento de hasta 5 MB más cabeceras multipart).

## Validación local

```bash
docker compose build gateway
docker compose up -d gateway
curl -k --tlsv1.3 -i https://127.0.0.1:${GATEWAY_HOST_PORT:-8443}/health
python3 scripts/verificar_e2e_gateway.py --base-url https://127.0.0.1:${GATEWAY_HOST_PORT:-8443} --insecure
```
