from django.apps import AppConfig


class EstudiantesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "estudiantes"

    def ready(self) -> None:
        import shared.drf_jwt  # noqa: F401
        from estudiantes import schema  # noqa: F401
