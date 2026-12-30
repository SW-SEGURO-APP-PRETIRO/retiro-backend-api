import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cuentas", "0003_estado_previo"),
    ]

    operations = [
        migrations.CreateModel(
            name="AvisoPendiente",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "cola",
                    models.CharField(choices=[("retiros.revocaciones", "ms-retiros")], max_length=30),
                ),
                ("cuerpo", models.TextField()),
                ("intentos", models.PositiveIntegerField(default=0)),
                ("creado_en", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(cola="retiros.revocaciones"), name="ck_aviso_bloqueo_cola")
                ],
            },
        ),
    ]
