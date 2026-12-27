# ms-retiros

Pases QR y retiros. Base propia: `db_retiros`, con cuatro tablas. Hoy solo **emite** pases (BE-3.1, #31).

- `SesionSalida`: sesión del QR dinámico de un padre o de un fijo. No es la jornada del guardia.
- `PaseQR`: un código. El dinámico tiene una fila por rotación; el estático, una para todo su rango.
- `PaseEstudiante`: estudiante del pase, con su propia autorización.
- `Retiro`: entrega de un estudiante. La tabla existe; la escribe BE-3.5.

## Endpoints

Contrato: [`contracts/openapi-ms-retiros.yaml`](../../contracts/openapi-ms-retiros.yaml).

| Ruta | Quién | Qué hace |
|---|---|---|
| `POST /api/v1/retiros/sesiones/` | `PADRE` con su propio pase, `CUIDADOR_FIJO` | Abre la sesión y entrega el primer código. |
| `POST /api/v1/retiros/sesiones/<id>/rotar/` | El dueño de la sesión | Entrega el siguiente código. La app lo pide antes de cada 30 s. |
| `POST /api/v1/retiros/pases/estaticos/` | El `PADRE` que autorizó al temporal | La primera vez crea el código (201). Después devuelve el mismo (200). |

El perfil, el rol y el plantel salen del JWT; si vienen en el cuerpo se ignoran. Ninguna pide `step_up`
(`contracts/jwt.md`). Un pase ajeno responde 404, igual que uno que no existe.

| Código | Caso |
|---|---|
| 403 | Rol no permitido, autorización no vigente, sin vínculo con el estudiante o plantel suspendido. |
| 409 | Fuera de horario, sesión terminada, pase alterado, o ya no hay copia del código estático. |
| 503 | No responde una dependencia. No se emitió nada. |

## Horario (`retiros/horario.py`)

Con el reloj del servidor y la zona horaria del plantel. La hora de salida es la especial del
estudiante o, si no tiene, la de su curso.

| Pase | Se genera | Vence |
|---|---|---|
| Normal | De 06:00 a la hora de salida, ambas incluidas | Hora de salida + holgura |
| Anticipada | Antes de la hora de salida | 20 minutos después de abrirla |
| Temporal | Desde que se autoriza hasta el fin del rango | Cada día, a la hora de salida + holgura |

- Cada código dinámico dura 30 s, o menos si la sesión termina antes. Al rotar, el anterior deja de valer.
- Abrir otra sesión de la misma autorización cierra la anterior: solo hay un código dinámico vivo.
- La hora y la holgura se leen al emitir. Si el colegio las cambia después, los pases ya emitidos no cambian.

## El código (`retiros/tokens.py`)

`secrets.token_urlsafe(32)`: 256 bits de azar, 43 caracteres. No contiene ids, nombres ni fechas, y no
se deriva de ningún dato. La base guarda solo su SHA-256. El código en claro va únicamente en la
respuesta, con `Cache-Control: no-store`, y nunca en los logs.

### Cómo se vuelve a mostrar el estático (`retiros/copias.py`)

El temporal usa el mismo código todos los días, pero con el hash no se puede reconstruir. La copia se
guarda **cifrada en Redis**, no en la base, y se borra sola cuando vence el pase.

| Alternativa | Por qué no |
|---|---|
| Calcularlo con una HMAC del id | No es azar nuevo: quien tenga la llave puede calcular todos los códigos. |
| Guardarlo cifrado en la base | La base debe guardar solo el hash. |
| Mostrarlo una sola vez | Si el padre pierde la imagen, se queda sin código. |
| Crear otro al volver a mostrarlo | Dejaría sin efecto el que ya compartió. |

- La llave de cifrado se deriva con HKDF de `HMAC_PASES_KEY`, que solo tiene este servicio. No se usa la
  Fernet compartida: otros servicios la tienen y entran al mismo Redis.
- Al leer la copia se comprueba que su hash sea el del pase.
- **Límite:** si Redis pierde los datos, el código ya compartido sigue valiendo, pero no se puede volver a
  mostrar (409). El padre revoca la autorización y crea otra.

## Firma de los pases (`retiros/firma.py`)

HMAC-SHA256 con `HMAC_PASES_KEY`, distinta de la llave de autorizaciones. Cubre todos los campos de
`PaseQR`, sus estudiantes con su autorización y los límites de su `SesionSalida`. Así se detecta un
cambio hecho por SQL. No detecta que se restaure una fila antigua completa con su firma.

Regla para quien escriba en estas tablas (BE-3.2 a BE-3.5): comprobar la firma, cambiar y volver a
firmar en la misma transacción. Nunca volver a firmar una fila con la firma mala.

## Otros servicios (`retiros/puertos.py`)

Se consultan en cada emisión y fallan cerrados.

| Servicio | Qué se pregunta | Con qué |
|---|---|---|
| `ms-cuidadores` | `internos/autorizaciones/<id>/verificacion/`: si puede retirar hoy | `X-Internal-Service-Token` |
| `ms-cuidadores` | `autorizaciones/<id>/`: qué padre pidió al temporal | JWT |
| `ms-estudiantes` | `<id>/`: vínculo, estado, curso y hora especial | JWT |
| `ms-instituciones` | `mi-institucion/` y `cursos/<id>/`: zona, holgura y hora de salida | JWT |

Al rotar se vuelve a consultar a `ms-cuidadores` y a `ms-estudiantes`: una revocación corta la sesión.

### Lo que todavía no funciona de extremo a extremo

- **Cuidador fijo:** `ms-estudiantes` solo muestra un estudiante a `ADMIN_ESCOLAR` y a su `PADRE`. Al fijo le
  responde 403, así que no hay hora de salida y aquí recibe **503**. Las pruebas usan un puerto simulado.
  Falta que `ms-estudiantes` ofrezca esa consulta.
- **Padre:** su propia autorización (`es_titular`) la crea `ms-estudiantes` llamando a la ruta interna de
  `ms-cuidadores`. Esa llamada aún no existe, así que hoy no tiene qué autorización usar.
- **Temporal:** `ms-cuidadores` responde 503 al crearlo hasta que conecte el almacén de fotos.

## Para los siguientes issues

- **#32:** buscar por `hash_token`, comprobar la firma y consumir. En el estático se anota
  `ultimo_dia_consumido`; no pasa a `USADO`. Un código reemplazado queda `EXPIRADO`; al consumir uno
  dinámico hay que cerrar también su sesión.
- **#32 y #34:** `PaseQR.expira_en` del estático es el fin del último día. Quien valida debe comprobar además
  el inicio del rango y el límite de ese día (`Horario.vence(dia)`).
- **#33:** `ANULADO` queda libre para las revocaciones. `autorizacion_ids` ya es una lista; hoy admite una.

## Configuración

Las variables están en [`.env.example`](.env.example). En Compose recibe los secretos `jwt_public_key` y
`hmac_pases_key`. La clave debe ser texto de al menos 32 caracteres. Para agregarla sin cambiar las
llaves que ya tienes:

```bash
python scripts/generar_secretos_locales.py --faltantes
```

Después agrega `HMAC_PASES_KEY_FILE=./shared/keys/hmac_pases.key` a tu `.env`; sin ella Compose no arranca.

## Logs

Sesión abierta, código rotado y estático emitido o mostrado (INFO); emisión negada con su motivo
(WARNING); dependencia caída o firma inválida (ERROR). Llevan identificadores, nunca el código, su hash,
el JWT ni nombres.

## Pruebas

Usan SQLite en memoria, sin servicios externos ni llaves reales. Desde esta carpeta:

```bash
pip install -r requirements.txt
pytest
```

- `tests/test_criterios_be31.py`: los criterios de #31.
- `tests/test_seguridad.py`: identidad, autorización, dependencias caídas y firma.
- `tests/test_configuracion.py`: arranque y contrato al día.

SQLite no demuestra la concurrencia: el turno por autorización (`sp_getapplock`) necesita SQL Server.

Para regenerar el contrato después de cambiar un endpoint:

```bash
PYTHONPATH=../.. python manage.py spectacular --settings=tests.settings \
  --file ../../contracts/openapi-ms-retiros.yaml --validate --fail-on-warn
```
