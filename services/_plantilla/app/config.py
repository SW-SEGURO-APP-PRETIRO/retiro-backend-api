"""Configuración del servicio: todo sale de variables de entorno, nada secreto va en el código."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "plantilla"

    db_name: str
    db_user: str
    db_password: str
    db_host: str = "db"
    db_port: int = 1433

    jwt_public_key_path: str = "/app/contracts/jwt_public.pem"
    jwt_algorithm: str = "RS256"

    redis_url: str = "redis://redis:6379/0"

    @property
    def database_url(self) -> str:
        # mssql+pyodbc, igual driver que usa el monolito Django
        return (
            f"mssql+pyodbc://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}"
            f"/{self.db_name}?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes"
        )


settings = Settings()
