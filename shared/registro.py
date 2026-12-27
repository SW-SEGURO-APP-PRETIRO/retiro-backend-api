"""Configuración de logs: todo a la consola, que es lo que muestra `docker compose logs`.

Sin esto, con `DEBUG=False` Django no imprime el detalle de un error 500 y los avisos INFO se pierden.
"""

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"linea": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"consola": {"class": "logging.StreamHandler", "formatter": "linea"}},
    "root": {"handlers": ["consola"], "level": "INFO"},
    "loggers": {
        # Reemplaza los de Django, que con DEBUG=False solo escriben por correo.
        "django": {"handlers": ["consola"], "level": "INFO", "propagate": False},
        # Anota cada conexión en INFO.
        "pika": {"level": "WARNING"},
    },
}
