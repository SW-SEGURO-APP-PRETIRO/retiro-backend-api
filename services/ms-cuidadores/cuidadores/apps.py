from django.apps import AppConfig


class CuidadoresConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "cuidadores"

    def ready(self):
        from cuidadores import schema  # noqa: F401
