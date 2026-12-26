# ms-cuidadores

Cuidadores fijos y temporales. Base propia: `db_cuidadores`, con cuatro tablas.

- `Cuidador`: persona que retira. No guarda correo ni teléfono.
- `AutorizacionCuidador`: permiso de un cuidador para un estudiante. Sus reglas llegan con BE-2.5.
  Estados: `PENDIENTE`, `APROBADA`, `RECHAZADO`, `REVOCADO` y `COMPLETADA`, como en `docs/`.
- `PropuestaFijo`: datos con los que cada padre registró a un fijo. Guarda el correo cifrado con
  Fernet hasta crear la cuenta y, después, solo su huella HMAC para poder comparar.
- `PersonaBloqueada`: quién no puede retirar a un estudiante. Sus reglas llegan con BE-2.6.

## Reglas (`cuidadores/services.py`)

- Solo un `PADRE` con `step_up: true` registra cuidadores. El plantel sale del JWT.
- **Fijo:** una fila por persona y plantel. Si otro padre ya la registró, se reutiliza sin cambiar
  sus datos. `perfil_id` queda vacío hasta que el colegio lo aprueba.
- **Cuenta del fijo** (`activar_fijo`): al aprobarlo, el puerto `Cuentas` crea la cuenta, el perfil
  y la membresía y envía la clave temporal. Se guarda `perfil_id` y se borra el correo cifrado.
  Va fuera de toda transacción con bloqueos; si falla, el correo se conserva para reintentar.
- **Datos en conflicto:** evita que un padre registre primero la cédula de un cuidador ajeno con su
  propio correo y reciba la clave.
  - Si el nombre o el correo difieren de los válidos, la propuesta queda en `CONFLICTO`, con su foto,
    y se publica `cuidador.conflicto_datos` en `audit.events`, sin datos personales. Tildes,
    mayúsculas y espacios no cuentan.
  - El padre recibe la misma respuesta que en un alta normal. Los endpoints tampoco deben mostrarle
    los datos que registró otro padre.
  - Sin cuenta creada, un conflicto abierto impide crearla. Con cuenta, solo bloquea al padre cuyos
    datos difieren. `exigir_sin_conflicto` se llama **antes de aprobar** cada solicitud (BE-2.5).
  - `resolver_conflicto`: solo un `ADMIN_ESCOLAR` del plantel, con `step_up`, tras verificar a la
    persona. Con cuenta creada no permite aceptar otros datos: antes hay que bloquearla y corregirla
    en `ms-auth`.
  - Si solo se registra el impostor no hay con qué comparar: el colegio debe verificar la identidad y
    el correo también en la primera aprobación.
- **Temporal:** una fila por registro, sin cuenta ni perfil.
- **Titular** (`es_titular`): el propio padre. Usa su perfil, no crea otra cuenta y no guarda foto.

## Foto del documento (`cuidadores/fotos.py`)

Solo PNG: se comprueban la extensión y el tipo MIME. La validación, la limpieza de metadatos y el
cifrado son los de `shared/fotos_documento.py`: cabecera, máximo 5 MB y 20 megapíxeles, mínimo
200 px por lado. La llave se lee de `FERNET_KEY_PATH`; también cifra el correo del fijo y genera su huella.

## Pendiente

- Endpoints y contrato OpenAPI, incluidos listar y resolver conflictos y avisar al colegio.
- Llamar a `exigir_sin_conflicto` al aprobar (BE-2.5) y borrar en la retención las fotos y correos de
  `PropuestaFijo` que ya no hagan falta, sin borrar la huella (BE-2.6).
- Corregir en `ms-auth` una cuenta que ya se creó con el correo equivocado.
- Conectar el puerto `Cuentas` con `ms-auth`, `ms-identidades` y el correo SMTP.
- Guardar las fotos en MinIO (BE-5.2). `services.py` ya recibe el almacén como parámetro.
- Registrar el servicio en `docker-compose.yml` y en el gateway.

## Pruebas

Usan SQLite en memoria, sin servicios externos ni llaves reales. Desde esta carpeta:

```bash
pip install -r requirements.txt
pytest
```
