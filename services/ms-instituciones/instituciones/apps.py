from django.apps import AppConfig


class InstitucionesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "instituciones"

    def ready(self) -> None:
        import instituciones.schema  # noqa: F401
