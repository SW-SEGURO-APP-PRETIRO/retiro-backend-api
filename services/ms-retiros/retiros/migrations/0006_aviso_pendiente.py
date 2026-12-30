import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("retiros", "0005_retiro_por_dia_y_huerfanas"),
    ]

    operations = [
        migrations.CreateModel(
            name="AvisoPendiente",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "cola",
                    models.CharField(
                        choices=[("audit.events", "Auditoría"), ("notificaciones.eventos", "Notificaciones")],
                        max_length=30,
                    ),
                ),
                ("clave", models.CharField(max_length=80)),
                ("cuerpo", models.TextField()),
                ("intentos", models.PositiveIntegerField(default=0)),
                ("creado_en", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("cola__in", ["audit.events", "notificaciones.eventos"])),
                        name="ck_aviso_cola",
                    ),
                    models.UniqueConstraint(fields=("cola", "clave"), name="uq_aviso_cola_clave"),
                ],
            },
        ),
    ]
