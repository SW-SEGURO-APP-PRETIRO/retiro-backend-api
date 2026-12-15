# ms-identidades

Perfiles civiles y roles por plantel. Base propia: `db_identidades`, con dos tablas.

- `PerfilPersona`: datos civiles de cada usuario con cuenta. La cédula es obligatoria y única.
- `MembresiaInstitucion`: rol de una cuenta en un plantel. `GUARDIA` lleva además puerta, hora de
  inicio, hora de fin y días, en un solo tramo. `dias_semana` guarda días ISO: `1,2,3,4,5` es de
  lunes a viernes.

## Reglas (`identidades/services.py`)

- Solo un `ADMIN_ESCOLAR` activo del plantel, con `step_up: true`, da de alta, desactiva o reactiva.
- El plantel sale del JWT. Ninguna función recibe `institucion_id`.
- `ADMIN_SISTEMA` no tiene membresía.
- La cuenta necesita un perfil. Para `PADRE`, el perfil necesita la foto del documento.
- No se puede desactivar al último `ADMIN_ESCOLAR` activo.
- Desactivar no borra la fila: se reactiva la misma.

## Estado

Están las tablas, las reglas y sus pruebas. Faltan los endpoints, el OpenAPI, la comprobación de
que la puerta pertenece al plantel y el evento `membresia.desactivada`. Por ahora solo responde
`GET /health`.

## Pruebas

No necesitan SQL Server, Redis ni RabbitMQ:

```bash
cd services/ms-identidades
pip install -r requirements.txt
pytest
```
