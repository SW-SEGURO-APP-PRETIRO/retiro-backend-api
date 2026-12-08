"""Conexión a la base de datos propia de este servicio (una BD por microservicio, regla del backlog)."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Session:
    """Dependencia de FastAPI: una sesión por petición, siempre cerrada al final."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
