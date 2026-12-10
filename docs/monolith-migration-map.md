# Mapa de migración del monolito

Este inventario relaciona lo que existe hoy en `src/` con los nueve servicios y las 21 tablas definidos en [la arquitectura objetivo](microservices-architecture.md) y el [modelo de datos objetivo](database-model.md). Describe el código encontrado; no implica que la migración ya esté implementada ni autoriza a eliminar módulos.

La fuente de verdad del comportamiento actual son los modelos, vistas, servicios, rutas, migraciones y pruebas del monolito. El modelo antiguo contiene 20 tablas en siete dominios; las 21 tablas son el diseño objetivo y añaden `PerfilPersona` y `MembresiaInstitucion`, además de separar notificaciones y chat.

**Límite de alcance:** se respeta el modelo objetivo aprobado de 21 tablas; este mapa no añade tablas. Si el código existente requiere datos que el modelo no contempla, se registra como brecha y se resuelve en el issue del responsable o en un issue de decisión, sin cambiar el esquema hasta tener aprobación.

## 1. Mapa por módulo y responsabilidad

| Código actual | Funcionalidad, API y pruebas encontradas | Destino objetivo | Estado para la migración |
|---|---|---|---|
| [`apps/instituciones`](../src/apps/instituciones) | Institución, cursos, puertas; registro, revisión, aprobación/rechazo, suspensión/reactivación y administración de cursos/puertas. Rutas bajo `/api/v1/instituciones/`. El registro web está en `panel_escolar`; también existe registro REST. Pruebas de registro y administración en [`test_registro.py`](../tests/test_registro.py) y [`test_panel.py`](../tests/test_panel.py). | `ms-instituciones`; la cuenta del Administrador Escolar pasa a `ms-auth` y su perfil/membresía a `ms-identidades`. | Hay dos flujos de registro distintos: el web guarda la contraseña elegida; el REST genera una contraseña temporal y la devuelve en la respuesta. Alinear ambos con el flujo acordado antes de conservar un contrato. `TokenVerificacion` y el estado `PENDIENTE_VERIFICACION` no participan en el flujo activo; revisar sus referencias visuales y retirarlos del modelo objetivo, conservando el historial de migraciones aplicado. |
| [`apps/cuentas`](../src/apps/cuentas) | `Usuario`, `Estudiante` y `RelacionPadreEstudiante`; CRUD de cuentas, estudiantes y relaciones bajo `/api/v1/cuentas/`. Tiene reglas de pertenencia a cursos e institución, datos personales y credenciales mezclados en `Usuario`. Cobertura en [`test_estudiantes.py`](../tests/test_estudiantes.py) y escenarios de roles en [`test_panel.py`](../tests/test_panel.py). | `Usuario` se divide entre `ms-auth` y `ms-identidades`; estudiantes y vínculos padre-estudiante pasan a `ms-estudiantes`. | No trasladar el modelo `Usuario` completo. Convertir las referencias de padre a perfil y resolver institución/rol mediante los contratos de identidad; revisar las FKs locales que hoy vinculan Usuario y Estudiante. |
| [`apps/autenticacion`](../src/apps/autenticacion) | Inicio/cierre de sesión, perfil, cambio obligatorio de contraseña y recuperación; rutas bajo `/api/v1/autenticacion/`. Usa sesiones Django. Implementa bloqueo tras 3 intentos fallidos por 15 minutos y auditoría directa. Pruebas principalmente en [`test_panel.py`](../tests/test_panel.py). | `ms-auth`, incluido `TokenRecuperacion`. | La autenticación objetivo requiere JWT RS256; el monolito usa `SessionAuthentication`. TOTP solo tiene campo y código comentado, no está activo. El token de recuperación actual vence en 30 minutos, mientras la arquitectura objetivo especifica 15. |
| [`apps/cuidadores`](../src/apps/cuidadores) | Cuidadores, autorizaciones y personas bloqueadas; solicitud, aprobación, rechazo y revocación bajo `/api/v1/cuidadores/`. Aprobar un cuidador fijo crea una cuenta con contraseña temporal y la envía por correo; si falla el envío, revierte la aprobación. Hay cobertura de flujos en [`test_panel.py`](../tests/test_panel.py). | `ms-cuidadores`, con dependencias contractuales hacia `ms-auth`, `ms-identidades`, `ms-estudiantes` y `ms-notificaciones`. | El flujo de contraseña temporal coincide con la decisión acordada, pero el esquema actual guarda `usuario_id`, correo/teléfono y foto binaria en `Cuidador`; el objetivo usa `perfil_id` para fijos, no guarda correo/teléfono del temporal y almacena claves de objetos cifrados. No encontré la regla de máximo cinco autorizaciones vigentes por estudiante en este módulo. `PersonaBloqueada` tampoco tiene los campos objetivo `motivo` y `activa`. |
| [`apps/retiros`](../src/apps/retiros) | Solo contiene modelos y migración para `SesionSalida`, `PaseQR`, `PaseEstudiante` y `Retiro`. No hay `views.py`, `services.py`, `urls.py`, rutas REST/WebSocket ni pruebas específicas de retiro. `cuentas.services` consulta estas tablas para impedir borrar estudiantes con historial. | `ms-retiros`. | El modelo no equivale a una implementación funcional: faltan emisión/rotación/consumo de QR, validación de autorización, entrega parcial, persistencia transaccional y flujo de evidencia. `PaseEstudiante` aún no enlaza `autorizacion_id`; las fotos siguen como campos binarios, no claves de Object Storage. |
| [`apps/chat`](../src/apps/chat) | Mezcla `Notificacion` con salas, participantes y mensajes. Incluye REST bajo `/api/v1/notificaciones/` y `/api/v1/chat/`, además de `WS /ws/notificaciones/`; el WebSocket usa sesión Django. Pruebas en [`test_presencia.py`](../tests/test_presencia.py) y escenarios de chat en [`test_panel.py`](../tests/test_panel.py). | `Notificacion` y push a `ms-notificaciones`; salas, participantes, mensajes y WSS a `ms-chat`. | Separar dominios y contratos antes de retirar este módulo. El código actual de `ms-notificaciones` añade `LecturaMensajeChat` y `DispositivoFCM`, que no forman parte del modelo objetivo de 21 tablas. No añadirlas al esquema: Eve y Génesis deben registrar en sus issues cómo tratar esa discrepancia dentro del alcance aprobado o elevar una propuesta separada antes de cambiarlo. |
| [`apps/auditoria`](../src/apps/auditoria) | Bitácora de solo adición, cadena SHA-256 y consultas técnicas/operativas de solo lectura bajo `/api/v1/auditoria/`. Otros módulos escriben directamente en su tabla mediante `_registrar_auditoria`. Cobertura parcial en [`test_panel.py`](../tests/test_panel.py). | `ms-auditoria`. | El servicio existente ya consume eventos RabbitMQ, pero el monolito escribe de forma síncrona y directa. Migrar los productores a eventos idempotentes; no conectar ambos mecanismos sin definir cómo evitar eventos perdidos o duplicados. Hay discrepancia documental: el servicio/arquitectura contempla `ip_origen`, pero el modelo objetivo no lo lista. |
| [`apps/panel_escolar`](../src/apps/panel_escolar), [`apps/panel_sistema`](../src/apps/panel_sistema), [`static/`](../src/static) y [`templates/`](../src/templates) | Paneles web renderizados por Django con JavaScript/CSS, autenticación por sesión y protección CSRF. El panel escolar contiene también el formulario de postulación institucional. Pruebas de rutas/roles y frontend en [`test_panel.py`](../tests/test_panel.py) y [`frontend.test.mjs`](../tests/frontend.test.mjs). | Pantallas administrativas en `retiro-admin-web`; las APIs permanecen en los servicios backend. | Mantenerlos como referencia hasta que las pantallas web reemplacen los flujos y los contratos estén disponibles. No hay una aplicación móvil en `src/`; el móvil consume el backend desde otro repositorio. |

## 2. Flujos de negocio observados

### Postulación y aprobación de institución

- El formulario web en `/autenticacion/registrar/` recoge la contraseña elegida por el Administrador Escolar. La institución y la cuenta quedan pendientes; al aprobar el Administrador del Sistema, el código activa ambas y envía un correo de decisión. No se usa `TokenVerificacion`.
- El endpoint REST `POST /api/v1/instituciones/` tiene otro comportamiento: no recibe contraseña, genera una temporal y la devuelve en la respuesta. Al aprobar, el correo comunica que se use la contraseña elegida en el formulario. Alinear este endpoint y el mensaje de aprobación con el flujo acordado antes de publicar el contrato.

### Solicitud de cuidador fijo

- El padre registra al cuidador con su correo y solicita la autorización para un estudiante.
- Al aprobarla, el Administrador Escolar provoca la creación de la cuenta del cuidador fijo y el envío de una contraseña temporal de cambio obligatorio. Si el envío del correo falla, la operación de aprobación se revierte.
- Este comportamiento coincide en lo principal con el flujo acordado. Para la migración, la cuenta/credenciales deben pertenecer a `ms-auth` y los datos civiles/membresía a `ms-identidades`; `ms-cuidadores` debe referenciarlos por contrato.

## 3. Tabla por tabla: del esquema legado al objetivo

| Tabla/modelo del monolito | Destino objetivo | Diferencia o trabajo pendiente |
|---|---|---|
| `Institucion` | `ms-instituciones.Institucion` | Conservar el dominio; alinear estado/registro con la aprobación sin verificación previa. El objetivo añade zona horaria y plazo de retención. |
| `Curso` | `ms-instituciones.Curso` | Conservar; validar que toda referencia entre servicios use `curso_id`, no FK entre bases. |
| `Puerta` | `ms-instituciones.Puerta` | Conservar; la puerta asignada al guardia pasa a `MembresiaInstitucion` en `ms-identidades`. |
| `TokenVerificacion` | Sin tabla objetivo | No encontré uso en vistas o servicios; solo modelo/migración y textos de estado en la UI. Retirar del modelo activo tras confirmar la estrategia de migración, no borrar una migración ya aplicada. |
| `Usuario` | `ms-auth.Usuario` + `ms-identidades.PerfilPersona` + `ms-identidades.MembresiaInstitucion` | Hoy combina correo/contraseña, datos civiles, rol, institución, puerta y controles de seguridad. Repartir campos y redefinir las referencias; no copiar la tabla tal cual. |
| `Estudiante` | `ms-estudiantes.Estudiante` | La foto actual es binaria (`foto_cifrada`); el objetivo usa `foto_key` en Object Storage. Alinear también curso, estado y reglas de retención. |
| `RelacionPadreEstudiante` | `ms-estudiantes.RelacionPadreEstudiante` | Hoy FK directa a `Usuario`; el objetivo enlaza a `padre_perfil_id` y mantiene referencias entre servicios por ID. |
| `TokenRecuperacion` | `ms-auth.TokenRecuperacion` | Ya guarda hash y estado de uso. La vigencia actual es 30 minutos; la arquitectura objetivo indica 15. |
| `Cuidador` | `ms-cuidadores.Cuidador` | Hoy enlaza por `usuario_id` y mezcla correo/teléfono/foto binaria. El objetivo usa `perfil_id` para fijos y clave de objeto para documento temporal; temporales sin cuenta, perfil, correo ni teléfono. |
| `AutorizacionCuidador` | `ms-cuidadores.AutorizacionCuidador` | El flujo de solicitud/aprobación/rechazo/revocación existe. Comparar estados y campos con el objetivo, incluido `consumida_en`; falta comprobar/implementar el límite de cinco autorizaciones vigentes por estudiante. |
| `PersonaBloqueada` | `ms-cuidadores.PersonaBloqueada` | La tabla actual registra institución, estudiante, cédula, autor y fecha; el objetivo también describe motivo y estado activo. |
| `SesionSalida` | `ms-retiros.SesionSalida` | Existe el modelo, pero no la lógica/endpoints de sesiones y rotación. |
| `PaseQR` | `ms-retiros.PaseQR` | Existe el modelo/hash, pero no emisión, validación, anti-replay ni consumo implementados en rutas o servicios del monolito. |
| `PaseEstudiante` | `ms-retiros.PaseEstudiante` | El objetivo agrega la referencia por ID a la autorización individual que respalda cada estudiante del pase. |
| `Retiro` | `ms-retiros.Retiro` | Existe el modelo y cálculo de fecha local, pero no el proceso de entrega. Foto binaria actual frente a `foto_entrega_key` cifrada en el objetivo. |
| `Notificacion` | `ms-notificaciones.Notificacion` | Conservar como historial; separar del dominio de chat. Acordar qué eventos la crean y la estrategia de push. |
| `SalaChat` | `ms-chat.SalaChat` | Migrar a la base propietaria de chat; resolver referencias de institución por ID. |
| `SalaParticipante` | `ms-chat.SalaParticipante` | Migrar; referencia a usuario debe validarse con contratos, no con acceso a tablas de cuentas. |
| `MensajeChat` | `ms-chat.MensajeChat` | Migrar sanitización, WSS y retención conforme al modelo aprobado. `LecturaMensajeChat` existe actualmente en `ms-notificaciones`, pero no en el objetivo: no crear esa tabla como parte de la migración; Génesis debe documentar la brecha o proponer una decisión aparte. |
| `EventoAuditoria` | `ms-auditoria.EventoAuditoria` | Conservar la cadena de hashes y el acceso de solo lectura; cambiar escritura directa por eventos RabbitMQ y resolver la discrepancia de `ip_origen`. |

## 4. Código transversal e infraestructura

| Elemento actual | Qué presupone | Tratamiento en la migración |
|---|---|---|
| [`src/shared/tenancy`](../src/shared/tenancy) y [`tenancy.py`](../src/shared/middlewares/tenancy.py) | Un usuario de sesión con `institucion_id` y un único contexto de institución por petición; `TenantModel` filtra automáticamente ORM. | No copiar como dependencia ORM compartida entre servicios. Definir validación de tenant por servicio usando los claims/contratos aprobados. |
| [`permissions.py`](../src/shared/permissions.py) | Importa `Rol` de `apps.cuentas` y `Institucion` del monolito. | Reimplementar autorización en cada servicio a partir de claims/IDs y contratos; evitar importar modelos entre servicios. |
| [`api.py`](../src/shared/api.py), validadores y respuestas | Helpers HTTP, paginación y validación de cédula/RUC. | Candidatos a reutilizar como reglas/documentación; no son un paquete independiente listo para compartir entre repositorios. |
| [`config/settings.py`](../src/config/settings.py), [`config/urls.py`](../src/config/urls.py), ASGI | `AUTH_USER_MODEL = cuentas.Usuario`, sesión Django, una base SQL Server y rutas agregadas en un único proceso. El backend REST usa `SessionAuthentication`. | No es configuración de microservicios. Separar configuración, autenticación, rutas y salud por servicio. El comentario sobre `shared/utils/crypto.py` apunta a un archivo que no existe; no encontré implementación activa de cifrado Fernet/HMAC en `src/`. |
| [`docker-compose.yml`](../docker-compose.yml), [`Dockerfile`](../Dockerfile) y [`proxy/Caddyfile`](../proxy/Caddyfile) | Un proceso `app` monolítico, una base SQL Server, Redis y Caddy. | Conservar como entorno del monolito hasta definir/validar el reemplazo. La arquitectura objetivo necesita nueve servicios y nueve bases lógicas; el Compose actual no los levanta. |
| [`scripts/`](../scripts) y [`tests/`](../tests) | Semillas, vistas previas, reset de datos y pruebas orientadas a modelos/rutas del monolito. | Mantener para regresión del legado hasta que haya pruebas equivalentes en los repositorios nuevos; retirar o portar solo después de comprobar el flujo sustituto. |

## 5. Cobertura actual y huecos verificables

- Las pruebas del monolito cubren registro/aprobación institucional, autenticación y paneles, estudiantes, roles, flujos de cuidadores, bitácora de lectura, chat/presencia y frontend.
- No existe `tests/test_retiros.py`; tampoco hay vistas/servicios/rutas de retiros en `src/apps/retiros/`. Por tanto, las tablas de retiro no prueban que el flujo QR esté implementado.
- TOTP está expresamente reservado en el código; JWT no está configurado como autenticación DRF del monolito.
- Los modelos contienen campos para fotos cifradas y firmas HMAC, pero no encontré lógica activa en `src/` que cifre esas fotos o calcule esas firmas. Las claves de entorno existen; la utilidad citada en comentarios no.
- El esquema OpenAPI actual se genera desde las rutas del monolito. No sustituye contratos OpenAPI por microservicio; el plan de API existente describe endpoints propuestos y no debe tomarse automáticamente como contrato de los servicios.
- `services/ms-auditoria` ya tiene un consumidor de eventos y pruebas propias. `services/ms-notificaciones` ya tiene notificaciones, FCM y chat; además de las tablas definidas para esos dominios, incluye `DispositivoFCM` y `LecturaMensajeChat`, que no forman parte de las 21 tablas objetivo. Eve y Génesis deben tratarlas como brechas en sus issues, no incorporarlas al esquema aprobado sin autorización. Los servicios no están integrados como nueve contenedores en el Compose raíz.
- `.venv`, `.pytest_cache` y `__pycache__` son artefactos locales; no deben migrarse ni agregarse al repositorio.

## 6. Decisiones previas a retirar o mover código

1. Resolver el registro institucional duplicado: contraseña elegida en web frente a contraseña temporal generada/devuelta por REST; definir un único contrato.
2. Confirmar la retirada de `TokenVerificacion` del modelo activo y de las pantallas, manteniendo las migraciones históricas que ya hayan sido aplicadas.
3. Resolver en los issues de Eve y Génesis cómo tratar `DispositivoFCM` y `LecturaMensajeChat` sin ampliar el modelo aprobado; cualquier propuesta de cambio de esquema requiere aprobación separada. También comparar identidad/membresías, límite de cuidadores, personas bloqueadas, fotos cifradas y almacenamiento, y `ip_origen` de auditoría con el objetivo.
4. Completar y publicar contratos de autenticación/JWT, APIs y eventos antes de desconectar las rutas de sesión del monolito.
5. Implementar y probar el flujo de `ms-retiros`; no hay un reemplazo funcional que permita retirar hoy las tablas o referencias del monolito.
6. Preservar el monolito como referencia versionada antes de cualquier eliminación. No borrar `src/apps/`, sus migraciones ni los paneles en esta etapa.

**Conclusión:** el monolito es una fuente útil de reglas y flujos para instituciones, cuentas, autenticación, cuidadores, chat y auditoría. No es todavía una implementación funcional de los nueve microservicios: retiro es principalmente esquema, los límites entre dominios siguen acoplados a `Usuario`/sesión, y hay divergencias de campos y contratos que deben resolverse antes de limpiar código.
