from django.apps import AppConfig


class IdentidadesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "identidades"

    def ready(self):
        from identidades import schema  # noqa: F401
