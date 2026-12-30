from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from shared.django_settings import cargar_secreto_env, construir_configuracion_base
from shared.fotos_documento import MAX_FOTO_BYTES
from shared.registro import LOGGING  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env, _base = construir_configuracion_base(
    BASE_DIR,
    service_name_default="ms-retiros",
    app_name="retiros",
    description="Sesiones de salida y pases QR.",
)
globals().update(_base)

SPECTACULAR_SETTINGS["VERSION"] = "0.1.0"  # noqa: F405
REST_FRAMEWORK.update(  # noqa: F405
    DEFAULT_PARSER_CLASSES=["rest_framework.parsers.JSONParser"],
    DEFAULT_RENDERER_CLASSES=["rest_framework.renderers.JSONRenderer"],
    EXCEPTION_HANDLER="retiros.errores.manejar_error",
)

# Clave que firma los pases. Distinta de la de autorizaciones: ningún otro servicio la recibe.
HMAC_PASES_KEY = cargar_secreto_env(
    env, inline_var="HMAC_PASES_KEY", path_var="HMAC_PASES_KEY_PATH", strip_file=True
).encode("utf-8")
if len(HMAC_PASES_KEY) < 32:
    raise ImproperlyConfigured("La clave HMAC de los pases debe tener al menos 32 bytes.")

# Sin dirección o sin token no hay a quién preguntar: no se emite nada.
MS_CUIDADORES_URL = env("MS_CUIDADORES_URL", default="").strip().rstrip("/")
MS_ESTUDIANTES_URL = env("MS_ESTUDIANTES_URL", default="").strip().rstrip("/")
MS_INSTITUCIONES_URL = env("MS_INSTITUCIONES_URL", default="").strip().rstrip("/")
MS_IDENTIDADES_URL = env("MS_IDENTIDADES_URL", default="").strip().rstrip("/")
DEPENDENCIAS_TIMEOUT_SECONDS = env.float("DEPENDENCIAS_TIMEOUT_SECONDS", default=5.0)
INTERNAL_SERVICE_TOKEN = env("INTERNAL_SERVICE_TOKEN", default="").strip()
# Cada hermano consulta otros servicios, también en cada rotación. El contrato publicado usa este valor.
MAX_HERMANOS_POR_PASE = env.int("MAX_HERMANOS_POR_PASE", default=10)
if MAX_HERMANOS_POR_PASE < 1:
    raise ImproperlyConfigured("MAX_HERMANOS_POR_PASE debe ser al menos 1.")

# Cola de pase.emitido y retiro.confirmado. El arriendo evita que dos procesos publiquen la misma fila.
AVISOS_LOTE = env.int("AVISOS_LOTE", default=100)
AVISOS_ESPERA_SEGUNDOS = env.int("AVISOS_ESPERA_SEGUNDOS", default=5)
AVISOS_ARRENDAMIENTO_SEGUNDOS = env.int("AVISOS_ARRENDAMIENTO_SEGUNDOS", default=60)
AVISOS_MAX_INTENTOS_CUERPO = env.int("AVISOS_MAX_INTENTOS_CUERPO", default=5)
AVISOS_HILOS_MAX = env.int("AVISOS_HILOS_MAX", default=4)
if min(
    AVISOS_LOTE,
    AVISOS_ESPERA_SEGUNDOS,
    AVISOS_ARRENDAMIENTO_SEGUNDOS,
    AVISOS_MAX_INTENTOS_CUERPO,
    AVISOS_HILOS_MAX,
) < 1:
    raise ImproperlyConfigured("Los límites de avisos deben ser al menos 1.")

# Cifra la evidencia de entrega. Archivo fuera de la base y del repo (/run/secrets/fernet_key).
# El worker que solo anula pases, el que solo borra objetos y el que solo publica avisos
# reciben otra ruta: no descifran.
FERNET_KEY = cargar_secreto_env(
    env, inline_var="FERNET_KEY", path_var="FERNET_KEY_PATH", strip_file=True
).encode("utf-8")
if not FERNET_KEY:
    raise ImproperlyConfigured("FERNET_KEY no está configurada.")

# Una foto de 5 MB no cabe en el tope de 2.5 MB de Django. El margen es el multipart, no otra foto.
FILE_UPLOAD_MAX_MEMORY_SIZE = MAX_FOTO_BYTES
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_FOTO_BYTES + 64 * 1024

# Vacío: no se guarda evidencia. El job de purga y la API usan el mismo bucket.
MINIO_ENDPOINT_URL = env("MINIO_ENDPOINT_URL", default="").strip()
MINIO_ACCESS_KEY = env("MINIO_ACCESS_KEY", default="").strip()
MINIO_SECRET_KEY = env("MINIO_SECRET_KEY", default="").strip()
MINIO_BUCKET_EVIDENCIAS = env("MINIO_BUCKET_EVIDENCIAS", default="evidencias-retiro").strip()
MINIO_REGION = env("MINIO_REGION", default="us-east-1").strip()
