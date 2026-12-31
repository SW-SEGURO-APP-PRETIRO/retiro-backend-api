# Retiro Escolar Seguro

Backend y contratos del sistema de retiro escolar seguro. El producto está organizado en tres repositorios: este backend, la SPA administrativa y la aplicación móvil.

## Arquitectura objetivo

El backend se organiza en nueve microservicios con bases de datos aisladas por servicio. La web y la aplicación móvil consumen los servicios únicamente mediante los contratos publicados y el API Gateway.

La arquitectura, los requisitos funcionales y de seguridad, y el modelo objetivo son las referencias del producto:

- [Índice de documentación](docs/README.md)
- [Arquitectura e integración](docs/microservices-architecture.md)
- [Requisitos del sistema](docs/system-requirements.md)
- [Modelo de datos objetivo](docs/database-model.md)
- [Contratos congelados M0 (OpenAPI, JWT, WSS y eventos)](contracts/README.md)
- [Contrato JWT](contracts/jwt.md)
- [OpenAPI de `/api/v1/auth/*`](contracts/auth.openapi.json)
- [Despliegue, rotación de secretos y retiro de `src/`](docs/deployment-and-secrets.md)
- [Plantilla Django para nuevos servicios](services/_plantilla/README.md)

## Estado de implementación

Los **nueve microservicios** (`ms-auth`, `ms-identidades`, `ms-instituciones`, `ms-estudiantes`, `ms-cuidadores`, `ms-retiros`, `ms-notificaciones`, `ms-chat` y `ms-auditoria`), sus workers, el gateway Caddy y los contratos publicados en [`contracts/`](contracts/README.md) ya se encuentran en `main` (épicas `#5`–`#9` cerradas). Quedan en curso la integración con los clientes web y móvil (`#51`), las pruebas E2E a través del gateway (`#52`) y las pruebas de resiliencia y ensayo de release (`#53`). No asumir rutas o eventos fuera de los contratos publicados en `contracts/`.

`src/apps/` se conserva temporalmente en `main` como referencia para migrar reglas de negocio a los microservicios. `src/config/` y `src/shared/` también permanecen por ahora como contexto de apoyo; nada de `src/` debe importarse como dependencia de ejecución ni desplegarse como monolito. Las plantillas y recursos estáticos del monolito no se conservan en este repositorio: la interfaz nueva se implementa en `retiro-admin-web` con Vue. Retirar el código de referencia cuando los dominios correspondientes tengan reemplazos y pruebas verificadas.

## Repositorios del producto

- [Backend API](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api): microservicios, persistencia, contratos, eventos e infraestructura.
- [Cliente web](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web): SPA administrativa para `ADMIN_SISTEMA` y `ADMIN_ESCOLAR`.
- [Aplicación móvil](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app): flujos de Padres y Guardias.

## Desarrollo y contribución

El directorio `services/_plantilla/` es el scaffold Django reutilizable; no copiar el proyecto monolítico para crear servicios. El `docker-compose.yml` raíz levanta las dependencias compartidas (SQL Server + `sql-init`, Redis, RabbitMQ, MinIO), el gateway Caddy y los nueve microservicios con sus workers.

Para iniciar el stack local, genera los secretos con `python scripts/generar_secretos_locales.py` (o copia `.env.example` a `.env` completando claves fuertes) y ejecuta `docker compose up -d`. Usa el README de cada servicio para sus comandos y pruebas. Los cambios se hacen en ramas vinculadas a issues y se integran mediante Pull Request con las pruebas del dominio afectado.

Al completar cada issue, su responsable también debe retirar los archivos y dependencias obsoletos de su dominio, después de que las pruebas propias y de integración confirmen el reemplazo. Coordinar cambios en componentes compartidos y registrar cualquier excepción o dependencia pendiente en el issue correspondiente.

## Iniciar un microservicio

### Fuentes de verdad

Antes de programar, leer la asignación del issue y consultar:

1. [Arquitectura de microservicios](docs/microservices-architecture.md): distribución de servicios y responsables (sección 6), integración GitHub y fases (sección 7).
2. [Requisitos del sistema](docs/system-requirements.md): reglas funcionales y controles de seguridad.
3. [Modelo de datos objetivo](docs/database-model.md): tablas propiedad de cada dominio.
4. [Contrato JWT](contracts/jwt.md), [OpenAPI de auth](contracts/auth.openapi.json), README del servicio y issue asignado.

Los planes de API/WebSocket no reemplazan el OpenAPI publicado por cada servicio. No implementar ni consumir endpoints que no tengan contrato y responsable acordados.

### Crear un servicio nuevo

Para un servicio que aún no existe, desde la raíz del backend en PowerShell:

```powershell
$service = 'ms-auth' # Reemplazar por el nombre asignado en el issue.
if (Test-Path "services\$service") { throw "La ruta services\$service ya existe; no sobrescribirla." }
Copy-Item -Recurse services\_plantilla "services\$service"
```

Seguir [`services/_plantilla/README.md`](services/_plantilla/README.md) para renombrar la app `core`, configurar sus settings y registrar el servicio. No usar la plantilla para sobrescribir `ms-auditoria` o `ms-notificaciones`: esos servicios ya tienen código y sus propios README.

Cada servicio implementa solo los datos de su dominio. Las referencias a otros dominios se resuelven por APIs/eventos y IDs; no se importan sus modelos ni se crean claves foráneas entre bases. Las bases, credenciales y variables son propias del servicio. No agregar secretos reales ni contraseñas a Git.

No ejecutar `docker compose up <servicio>` hasta que el servicio esté registrado en el Compose raíz y tenga dependencias, health check y base configurados. Los cambios de Compose, SQL init, `shared/jwt_auth.py` y `shared/event_bus.py` afectan a otros responsables: coordinarlos antes de fusionar.

### Contratos y coordinación

- `ms-auth` es el emisor JWT RS256; los otros servicios validan usando clave pública. Coordinar cualquier cambio a claims, expiración o autenticación con todos los consumidores y clientes.
- Publicar OpenAPI de rutas reales con permisos, payloads, errores y paginación. Web y móvil no deben inventar contratos.
- Para eventos RabbitMQ, acordar versión, productor, consumidores, identificador idempotente, payload, reintentos y comportamiento ante fallos. El helper compartido no es por sí mismo una especificación de eventos ni garantiza entrega transaccional.
- Resolver la transición del monolito (sesiones Django) a microservicios (JWT) antes de conectar clientes a autenticación. El WSS autentica el JWT en el primer mensaje JSON, sin token en la URL, y cierra con `4001` si no valida en 5 segundos (`contracts/jwt.md`). Si la URL trae `token`, ese valor no se usa y el socket cierra con `4001`.
- La integración no está completa hasta que el flujo real pase por el Gateway y las pruebas de contrato/integración cubran productores, consumidores y cliente afectado.

### Revisión automática (CI)

`.github/workflows/ci.yml` corre en cada PR y prueba solo los servicios que cambian. Un cambio en `shared/` o en el propio CI los prueba todos, igual que cada fusión en `main`. Un servicio nuevo entra solo si tiene `manage.py`, y falla si no trae `tests/settings.py` y al menos un `tests/test_*.py`. Si publica `contracts/openapi-<servicio>.yaml`, ese archivo debe ser igual al que genera el código. El job `infra` revisa `sql-init/`, el Compose y `.env.example`. El job `resultado` resume todos los demás.

Las pruebas usan SQLite: no comprueban concurrencia ni migraciones en SQL Server.

### Ramas e issues backend

Los servicios asignados se siguen en estos issues:

| Issue | Alcance |
|---|---|
| [#5](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/5) | `ms-chat`; extracción coordinada desde notificaciones |
| [#6](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/6) | `ms-auth` y `ms-retiros` |
| [#7](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/7) | `ms-auditoria` y `ms-notificaciones` |
| [#8](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/8) | `ms-instituciones` y `ms-estudiantes` |
| [#9](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/9) | `ms-identidades` y `ms-cuidadores` |

Crear una rama desde `main`, mantener el cambio en el alcance del issue, enlazarlo desde el PR y reportar migraciones, pruebas y contrato actualizado. Revisar la sección 6 de arquitectura para los responsables asignados.
