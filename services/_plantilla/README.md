# Plantilla de microservicio

No se levanta por sí sola: es la base que cada servicio copia y adapta. Para arrancar un servicio nuevo:

```bash
cp -r services/_plantilla services/<tu_servicio>
cd services/<tu_servicio>
cp .env.example .env   # y completa los valores
```

Luego:

1. Cambia `SERVICE_NAME` en `.env` y `DB_NAME` por el de tu servicio (p. ej. `auditoria_db`).
2. Agrega tus modelos en `app/models.py` (nuevo) y tus rutas en `app/routers/`.
3. Agrega una entrada a `docker-compose.yml` (build: `./services/<tu_servicio>`, su propia base en la misma instancia de SQL Server, puerto interno `8000`).
4. No toques `app/security.py` ni `app/config.py` salvo que el contrato en [`contracts/jwt.md`](../../contracts/jwt.md) cambie — y si cambia, avisa a los otros dos antes.

El `/health` y la validación de JWT ya funcionan sin tocar nada: solo agregas tu lógica de negocio en `app/routers/`.
