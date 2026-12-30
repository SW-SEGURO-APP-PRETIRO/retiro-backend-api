from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("retiros", "0004_sesionsalida_modalidad"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="retiro",
            name="uq_retiro_pase_estudiante",
        ),
        migrations.AddConstraint(
            model_name="retiro",
            constraint=models.UniqueConstraint(
                fields=("pase", "estudiante_id", "fecha_local"),
                name="uq_retiro_pase_estudiante_dia",
            ),
        ),
        migrations.CreateModel(
            name="EvidenciaHuerfana",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("institucion_id", models.PositiveBigIntegerField()),
                ("clave", models.CharField(max_length=255, unique=True)),
                ("creada_en", models.DateTimeField(default=django.utils.timezone.now)),
            ],
        ),
    ]
