# ms-cuidadores

Cuidadores fijos y temporales. Base propia: `db_cuidadores`, con cuatro tablas.

- `Cuidador`: persona que retira. No guarda correo ni teléfono.
- `AutorizacionCuidador`: permiso de un cuidador para un estudiante. Sus reglas llegan con BE-2.5.
  Estados: `PENDIENTE`, `APROBADA`, `RECHAZADO`, `REVOCADO` y `COMPLETADA`, como en `docs/`.
- `CorreoPendiente`: correo del fijo, cifrado con Fernet, hasta crear su cuenta.
- `PersonaBloqueada`: quién no puede retirar a un estudiante. Sus reglas llegan con BE-2.6.

## Reglas (`cuidadores/services.py`)

- Solo un `PADRE` con `step_up: true` registra cuidadores. El plantel sale del JWT.
- **Fijo:** una fila por persona y plantel. Si otro padre ya la registró, se reutiliza sin cambiar
  sus datos ni su correo. `perfil_id` queda vacío hasta que el colegio lo aprueba.
- **Cuenta del fijo** (`activar_fijo`): al aprobarlo, el puerto `Cuentas` crea la cuenta, el perfil
  y la membresía y envía la clave temporal. Se guarda `perfil_id` y se borra el correo pendiente.
  Va fuera de toda transacción con bloqueos; si falla, el correo se conserva para reintentar.
- **Temporal:** una fila por registro, sin cuenta ni perfil.
- **Titular** (`es_titular`): el propio padre. Usa su perfil, no crea otra cuenta y no guarda foto.

## Foto del documento (`cuidadores/fotos.py`)

Solo PNG: se comprueban la extensión y el tipo MIME. La validación, la limpieza de metadatos y el
cifrado son los de `shared/fotos_documento.py`: cabecera, máximo 5 MB y 20 megapíxeles, mínimo
200 px por lado. La llave se lee de `FERNET_KEY_PATH`; también cifra el correo pendiente.

## Pendiente

- Endpoints y contrato OpenAPI.
- Conectar el puerto `Cuentas` con `ms-auth`, `ms-identidades` y el correo SMTP.
- Guardar las fotos en MinIO (BE-5.2). `services.py` ya recibe el almacén como parámetro.
- Registrar el servicio en `docker-compose.yml` y en el gateway.

## Pruebas

Usan SQLite en memoria, sin servicios externos ni llaves reales. Desde esta carpeta:

```bash
pip install -r requirements.txt
pytest
```
