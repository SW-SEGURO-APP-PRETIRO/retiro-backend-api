"""Punto de entrada del servicio. Cada servicio copia esta plantilla y solo cambia:
- el título/nombre en FastAPI(...)
- los routers que incluye
- sus propios modelos (app/models.py) y rutas (app/routers/*.py)

Lo que NO cambia entre servicios: el patrón de /health, la validación de JWT (app/security.py)
y la conexión a su propia base de datos (app/db.py). Así cualquiera del equipo puede leer
cualquier servicio y ya sabe dónde está cada cosa.
"""
from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db

app = FastAPI(title=f"Retiro Escolar Seguro · {settings.service_name}")


@app.get("/health")
def health(db: Session = Depends(get_db)):
    """Igual que /salud/ en el monolito: responde 200 solo si además llega a su propia base de datos."""
    db.execute(text("SELECT 1"))
    return {"estado": "ok", "servicio": settings.service_name}


# Cada servicio agrega aquí sus propios routers, por ejemplo:
# from .routers import eventos
# app.include_router(eventos.router, prefix="/eventos", tags=["eventos"])
