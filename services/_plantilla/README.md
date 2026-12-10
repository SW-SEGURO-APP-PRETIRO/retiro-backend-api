# Plantilla de microservicio (Django + DRF)

Plantilla reutilizable para los microservicios Django de `services/`. No se toca directamente: se copia.

## Cómo usar

1. `cp -r services/_plantilla services/<tu-servicio>` (p. ej. `services/ms-auth`).
2. Renombrar la app `core/` al nombre real del servicio (p. ej. `identidad/`) y actualizar
   `INSTALLED_APPS` y `ROOT_URLCONF`/`urls.py` en `config/`.
3. Crear tu propio `.env` a partir de `.env.example`: cambiar `SERVICE_NAME` y `DB_NAME`
   (tu propia base; nadie más la usa).
4. **No tocar** `shared/jwt_auth.py` ni `shared/event_bus.py` sin coordinarlo con los
   responsables de los servicios afectados: los cambios pueden impactar a varios consumidores.
5. Escribir tus modelos en `models.py`, tus vistas en `views.py`, tus rutas en `urls.py`.
6. Agregar el servicio a `docker-compose.yml` (build context: la raíz del repo, dockerfile:
   `services/<tu-servicio>/Dockerfile`) y su base + login en `sql-init/init-databases.sql`.
7. Probar: `docker compose up --build <tu-servicio>` y pedir `GET /health`.

Detalle completo, con ejemplo de código y el contrato de JWT, en el documento de
organización de Backend (ver `contracts/jwt.md`).
