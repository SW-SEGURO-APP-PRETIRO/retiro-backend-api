# Guía de arranque del equipo

Guía práctica para que cada persona sepa qué implementar, qué documentación leer, cómo crear la estructura inicial y cómo coordinar los tres repositorios. Complementa el alcance resumido en cada README; no reemplaza los issues ni convierte el diseño futuro en funcionalidad ya implementada.

## 1. Mapa del proyecto

El producto se desarrolla en tres repositorios separados:

| Repositorio | Qué implementa | Quién lo consume |
|---|---|---|
| [`retiro-backend-api`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api) | Microservicios, APIs, reglas de negocio, persistencia, contratos, mensajería y Gateway. | Web y móvil |
| [`retiro-admin-web`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web) | Cliente administrativo Vue para `ADMIN_SISTEMA` y `ADMIN_ESCOLAR`. | Backend por HTTPS/WSS a través del Gateway |
| [`retiro-mobile-app`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app) | Cliente Flutter para Padres y Guardias. | Backend por HTTPS/WSS a través del Gateway |

No se deben unir estos repositorios ni dar acceso a los clientes a bases de datos, Redis, RabbitMQ o direcciones internas de microservicios.

## 2. Estado real y qué se puede empezar

Al revisar GitHub el 10 de diciembre de 2026:

- La arquitectura, el modelo de datos y el mapa entre monolito y microservicios están documentados en backend. La documentación de preparación quedó integrada en el PR [#11](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/pull/11).
- Backend tiene una plantilla Django reutilizable en `services/_plantilla/` y los servicios iniciales `ms-auditoria` y `ms-notificaciones`. Los otros servicios se implementan desde los issues backend #5–#9.
- Los repositorios web y móvil tienen el issue de alcance (#1 cada uno), pero sus `main` solo contienen un README: todavía no existe aplicación, configuración de paquetes ni comandos de build.
- En la revisión no había workflows de GitHub Actions. El CI descrito en la arquitectura es un objetivo pendiente, no un check que ya se pueda exigir.

**Se puede iniciar ya:** leer el alcance, crear la rama del issue, generar el scaffold del cliente, proponer la estructura de carpetas, implementar pantallas desacopladas, y desarrollar servicios backend desde la plantilla respetando su issue.

**Aún no se debe asumir:** que todos los endpoints, esquemas OpenAPI, WebSockets o eventos de la arquitectura están implementados. Los clientes pueden usar mocks claramente identificados para avanzar en UI, pero la integración real empieza cuando el backend publique el contrato del flujo.

## 3. Documentos que son fuente de verdad

Leer en este orden:

1. Este documento para el arranque, comandos y coordinación.
2. [`microservices-architecture.md`](microservices-architecture.md): stack, responsabilidades por persona, servicios objetivo, integración y fases. Las secciones 3, 4 y 6 describen diseño y propiedad; no prueban implementación.
3. [`system-requirements.md`](system-requirements.md): reglas de negocio y seguridad que debe cumplir el sistema.
4. [`database-model.md`](database-model.md): modelo objetivo aprobado de 21 tablas y propietario de cada dato.
5. [`contracts/jwt.md`](../contracts/jwt.md): contrato JWT compartido para los microservicios.
6. El README del servicio y el issue asignado: comandos, alcance y responsabilidad de limpieza del componente.

Usar únicamente contratos OpenAPI y eventos publicados por los servicios. Las rutas que no estén documentadas por su servicio propietario no deben asumirse disponibles.

## 4. Issues y propiedad del trabajo

Abrir el issue asignado antes de editar. El issue define el responsable; no ampliar el alcance de otro servicio sin coordinarlo.

| Responsable según el issue | Issue backend | Trabajo |
|---|---|---|
| Génesis Vásconez | [#5](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/5) | `ms-chat`; separar chat de `ms-notificaciones` con coordinación de su responsable. |
| Katiuska Lita | [#6](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/6) | `ms-auth` y `ms-retiros`. |
| Evelin Rocha | [#7](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/7) | `ms-auditoria` y `ms-notificaciones`; no ampliar chat ni cambiar el modelo aprobado por cuenta propia. |
| Eduardo Arcos | [#8](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/8) | `ms-instituciones` y `ms-estudiantes`. |
| Claudio Peñaherrera | [#9](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-backend-api/issues/9) | `ms-identidades` y `ms-cuidadores`. |
| Christian Puchaicela | [#1 web](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web/issues/1) | SPA administrativa. |
| Esteban | [#1 móvil](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app/issues/1) | Aplicación Flutter para Padres y Guardias. |

La infraestructura común (Compose raíz, Gateway, SQL Server, Redis, RabbitMQ, almacenamiento y CI) afecta varios servicios. Antes de cambiarla, acordar responsable y revisión con el equipo; no ocultar trabajo compartido dentro del issue individual de un microservicio.

## 5. Preparar el trabajo en GitHub

1. Instalar Git y, según el repositorio, Docker Desktop, Node.js LTS o Flutter con Android SDK.
2. Clonar el repositorio asignado y actualizar `main`:

   ```powershell
   git clone https://github.com/SW-SEGURO-APP-PRETIRO/<repositorio>.git
   Set-Location <repositorio>
   git switch main
   git pull --ff-only origin main
   ```

3. Crear una rama corta vinculada al issue, por ejemplo `feat/6-ms-auth` o `feat/1-admin-shell`.
4. Mantener el cambio dentro del repositorio y la responsabilidad asignados. No copiar archivos de otro repositorio para resolver la integración.
5. Abrir Pull Request a `main`, enlazar el issue, explicar pruebas y solicitar revisión. No hacer commits directos a `main`.

Los valores entre `< >` son marcadores que se reemplazan por el nombre/identificador real; no escribirlos literalmente en la terminal.

## 6. Backend: iniciar un microservicio

### Punto de partida existente

`services/_plantilla/` contiene un esqueleto Django reutilizable (`Dockerfile`, `manage.py`, `requirements.txt`, `config/` y `core/`). Su [`README`](../services/_plantilla/README.md) describe cómo copiarlo y adaptarlo. No usar `ms-auditoria` o `ms-notificaciones` como plantilla universal: son servicios con comportamiento y límites propios.

Desde PowerShell, en la raíz de `retiro-backend-api`, para un servicio nuevo:

```powershell
$service = 'ms-auth' # Cambiar por el servicio nuevo asignado en el issue.
if (Test-Path "services\$service") { throw "La ruta services\$service ya existe; no sobrescribirla." }
Copy-Item -Recurse services\_plantilla "services\$service"
```

Después:

1. Usar el nombre acordado en el issue (por ejemplo `services/ms-auth`); no crear una segunda variante del nombre.
2. Renombrar `core/` a la app del dominio y ajustar `INSTALLED_APPS`, settings y rutas como indica el README de la plantilla.
3. Definir dependencias y variables propias del servicio en sus archivos; `.env` local no se versiona.
4. Implementar únicamente tablas propiedad del servicio según `database-model.md`; referencias externas son IDs, no FKs ni imports de modelos de otro servicio.
5. Publicar endpoints, autenticación, permisos, errores y OpenAPI; agregar pruebas de dominio, permisos, tenancy y contrato.
6. Coordinar cambios de `shared/jwt_auth.py`, `shared/event_bus.py`, Compose raíz y SQL init porque afectan consumidores fuera de ese servicio.

No ejecutar `docker compose up <servicio>` hasta que ese servicio esté definido en el Compose raíz y sus dependencias/base estén configuradas. No copiar las contraseñas que aparecen como ejemplos en documentos SQL: deben ser variables locales/secretos de ambiente, nunca credenciales reales versionadas.

### Contratos antes de integrar

- **JWT:** `ms-auth` emite; otros servicios validan usando clave pública. El contrato de `contracts/jwt.md` es compartido: coordinar cambios antes de fusionar.
- **REST/OpenAPI:** documentar endpoints que efectivamente existen, campos, paginación, errores, permisos y ejemplos no sensibles. El cliente no debe integrar una ruta propuesta como si ya estuviera lista.
- **Eventos:** acordar nombre/versionado, productor, consumidores, identificador para idempotencia, payload mínimo, reintentos y comportamiento ante fallo. El helper `shared/event_bus.py` no reemplaza la definición del esquema ni resuelve por sí solo la entrega transaccional.
- **Datos:** una base lógica por servicio; no hacer joins entre bases ni depender de tablas de otro servicio.

## 7. Web: crear la estructura inicial

### Lo que existe y lo que falta

El repo [`retiro-admin-web`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-admin-web) todavía no contiene un proyecto Vite. La arquitectura selecciona Vue 3 + Vite + Pinia + Vue Router, pero no define una estructura de carpetas lista ni código de pantallas. Esta guía propone un punto de partida; se debe mantener simple y ajustar al issue #1.

### Scaffold inicial

Requisitos: Node.js LTS y npm. Desde la raíz clonada del repo:

```powershell
npm create vite@latest . -- --template vue-ts
npm install
npm install pinia vue-router
npm run dev
```

Si Vite advierte que el directorio ya contiene archivos, conservar `README.md` y `.git`; si la herramienta propone sobrescribir archivos existentes, cancelar y crear el scaffold en una carpeta temporal para integrar los archivos generados sin reemplazar documentación. Revisar `git status` y `package.json` antes del primer commit.

Estructura mínima sugerida (no existe aún):

```text
src/
  app/                 # bootstrap y configuración global
  router/              # rutas y guardas por rol
  layouts/             # estructuras administrativas
  features/            # autenticación, instituciones, estudiantes, auditoría...
  components/          # componentes reutilizables
  services/            # cliente HTTP y adaptadores de API
  stores/              # estado Pinia
  types/               # tipos propios o generados desde OpenAPI
  assets/
tests/
```

La propuesta no decide una librería HTTP, un generador OpenAPI ni toda la arquitectura de componentes. El equipo debe escogerlos al empezar la implementación y documentar la decisión. No incluir secretos en variables `VITE_*`: se publican en el navegador.

Tras el scaffold, verificar el comando `npm run build`. Agregar y configurar lint y pruebas antes de asumir que `npm run test` existe; el scaffold por sí solo no garantiza esos scripts.

## 8. Móvil: crear la estructura inicial

### Lo que existe y lo que falta

El repo [`retiro-mobile-app`](https://github.com/SW-SEGURO-APP-PRETIRO/retiro-mobile-app) todavía no contiene proyecto Flutter, `pubspec.yaml`, `lib/`, Android ni tests. La arquitectura selecciona Flutter y escaneo QR, pero no especifica router, gestor de estado ni organización de carpetas. Por eso se propone una estructura inicial, no una arquitectura ya aprobada.

### Scaffold inicial

Requisitos: Flutter SDK y Android SDK configurados. Primero validar el entorno:

```powershell
flutter doctor -v
```

Desde la raíz clonada, crear el proyecto Flutter con nombre Dart válido:

```powershell
flutter create --project-name retiro_mobile_app --platforms android,ios .
flutter pub get
flutter analyze
flutter test
```

Si `flutter create` propone reemplazar el README del repositorio, cancelar y generar el proyecto en una carpeta temporal; copiar/integrar el scaffold preservando el README y `.git`. Usar `--platforms android` si el alcance de entrega es solo Android; agregar iOS cuando el equipo vaya a probar esa plataforma.

Estructura mínima sugerida:

```text
lib/
  main.dart
  app/                 # bootstrap, rutas y configuración
  core/                # configuración por ambiente, red, manejo de errores
  features/
    auth/
    parent/
    guard/
    qr/
    notifications/
  shared/              # widgets/utilidades realmente reutilizables
test/
```

El equipo debe acordar el gestor de estado y navegación antes de añadir paquetes. La arquitectura menciona `mobile_scanner` y `web_socket_channel`; agregarlos solo cuando sus flujos y contratos estén definidos. Guardar credenciales de firma fuera del repo. Antes de publicar, confirmar que `flutter analyze`, `flutter test` y el build de la plataforma objetivo pasan.

## 9. Bloqueos que deben resolverse antes de integración real

El scaffold y las pantallas pueden avanzar; estas discrepancias deben resolverse antes de conectar los flujos correspondientes:

1. **Transición de autenticación:** confirmar qué backend y mecanismo de autenticación están realmente disponibles antes de conectar cada cliente; el contrato objetivo de microservicios usa JWT RS256.
2. **WebSocket y tokens:** `contracts/jwt.md` describe JWT en query string para WebSocket, pero las reglas de cliente prohíben tokens en URLs. Resolver y documentar un único mecanismo seguro antes de programar WSS.
3. **OpenAPI por servicio:** publicar esquemas de los endpoints implementados; los clientes solo consumen contratos versionados y vigentes.
4. **Eventos:** acordar un esquema versionado, colas, nombres y garantías de entrega/idempotencia entre productores, auditoría y notificaciones.
5. **Modelo de datos:** el modelo objetivo es la fuente de verdad. Los issues #5 y #7 ya advierten sobre tablas/campos de chat y FCM que no deben añadirse al esquema sin aprobación.
6. **Entorno integrado:** terminar de acordar el Compose, health checks, Gateway y dependencias locales antes de afirmar que los nueve microservicios corren juntos.

Crear un issue o una decisión documentada para cada discrepancia, con responsables de los servicios y clientes afectados. No bloquear el scaffold local esperando toda la infraestructura, pero tampoco simular que la integración ya existe.

## 10. Cuándo puede decirse “listo para iniciar”

Cada compañero puede empezar cuando tenga: (a) acceso al repo y su issue, (b) rama propia desde `main`, (c) los documentos de las secciones 3 y 4 leídos, (d) dependencias locales instaladas, y (e) límites entre su servicio y los consumidores acordados.

El primer hito de cada área:

- **Backend:** copia del scaffold solo para servicios nuevos, primer endpoint/health, modelo del dominio, pruebas y OpenAPI inicial; luego integración con Compose coordinada.
- **Web:** scaffold Vue, layout/rutas vacías por rol, cliente API separado y estados de carga/error; conectar datos cuando OpenAPI esté publicado.
- **Móvil:** scaffold Flutter, navegación inicial por rol, configuración por ambiente y pruebas de arranque; conectar QR/autenticación cuando sus contratos estén listos.

La integración conjunta empieza cuando una ruta real funciona desde el cliente a través del Gateway y está cubierta por pruebas de contrato/integración; tres proyectos que compilan por separado todavía no constituyen el sistema completo.
