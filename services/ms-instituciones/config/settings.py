from pathlib import Path

from shared.django_settings import construir_configuracion_base

BASE_DIR = Path(__file__).resolve().parent.parent

env, _base = construir_configuracion_base(
    BASE_DIR,
    service_name_default="ms-instituciones",
    app_name="instituciones",
    description="Microservicio de gestión institucional, cursos y puertas físicas.",
)
globals().update(_base)

MS_AUTH_URL = env("MS_AUTH_URL", default="").strip().rstrip("/")
MS_AUTH_TIMEOUT_SECONDS = env.float("MS_AUTH_TIMEOUT_SECONDS", default=5.0)
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
