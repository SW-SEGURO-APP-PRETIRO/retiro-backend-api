from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from shared.django_settings import cargar_secreto_env, construir_configuracion_base

BASE_DIR = Path(__file__).resolve().parent.parent

env, _base = construir_configuracion_base(
    BASE_DIR,
    service_name_default="ms-estudiantes",
    app_name="estudiantes",
    description="Microservicio de padrón estudiantil, vínculos padre-estudiante y fotos cifradas.",
)
globals().update(_base)

ESTUDIANTES_PAGE_SIZE = env.int("ESTUDIANTES_PAGE_SIZE", default=20)
ESTUDIANTES_MAX_PAGE_SIZE = env.int("ESTUDIANTES_MAX_PAGE_SIZE", default=100)
REST_FRAMEWORK["DEFAULT_PAGINATION_CLASS"] = "rest_framework.pagination.PageNumberPagination"  # noqa: F405
REST_FRAMEWORK["PAGE_SIZE"] = ESTUDIANTES_PAGE_SIZE  # noqa: F405

FERNET_KEY = cargar_secreto_env(
    env,
    inline_var="FERNET_KEY",
    path_var="FERNET_KEY_PATH",
    strip_file=True,
)

MINIO_ENDPOINT_URL = env("MINIO_ENDPOINT_URL", default="http://minio:9000")
MINIO_ACCESS_KEY = env("MINIO_ACCESS_KEY", default="")
MINIO_SECRET_KEY = env("MINIO_SECRET_KEY", default="")
MINIO_BUCKET_DOCUMENTOS = env("MINIO_BUCKET_DOCUMENTOS", default="documentos-identidad")
MINIO_REGION = env("MINIO_REGION", default="us-east-1")

FILE_UPLOAD_MAX_MEMORY_SIZE = 5_242_880
DATA_UPLOAD_MAX_MEMORY_SIZE = 5_242_880 + 64 * 1024
FILE_UPLOAD_HANDLERS = ["estudiantes.uploads.BoundedMemoryFileUploadHandler"]

INSTITUCION_ACTIVA_CACHE_TTL_SECONDS = env.int("INSTITUCION_ACTIVA_CACHE_TTL_SECONDS", default=30)

MS_INSTITUCIONES_URL = env("MS_INSTITUCIONES_URL", default="").strip().rstrip("/")
MS_INSTITUCIONES_TIMEOUT_SECONDS = env.float("MS_INSTITUCIONES_TIMEOUT_SECONDS", default=5.0)

MS_IDENTIDADES_URL = env("MS_IDENTIDADES_URL", default="").strip().rstrip("/")
MS_IDENTIDADES_TIMEOUT_SECONDS = env.float("MS_IDENTIDADES_TIMEOUT_SECONDS", default=5.0)

MS_CUIDADORES_URL = env("MS_CUIDADORES_URL", default="").strip().rstrip("/")
MS_CUIDADORES_TIMEOUT_SECONDS = env.float("MS_CUIDADORES_TIMEOUT_SECONDS", default=10.0)

# Token compartido para rutas `/internos/` (usado al registrar al padre titular en ms-cuidadores).
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
if INTERNAL_SERVICE_TOKEN and len(INTERNAL_SERVICE_TOKEN) < 32:
    raise ImproperlyConfigured("INTERNAL_SERVICE_TOKEN debe tener al menos 32 caracteres.")
