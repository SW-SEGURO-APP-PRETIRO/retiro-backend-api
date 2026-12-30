from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("retiros", "0003_anular_pases_sin_emisor"),
    ]

    operations = [
        migrations.AddField(
            model_name="sesionsalida",
            name="modalidad",
            field=models.CharField(
                choices=[("NORMAL", "Normal"), ("ANTICIPADA", "Anticipada")],
                default="NORMAL",
                max_length=10,
            ),
        ),
        migrations.AddConstraint(
            model_name="sesionsalida",
            constraint=models.CheckConstraint(
                condition=models.Q(modalidad__in=["NORMAL", "ANTICIPADA"]),
                name="ck_sesion_modalidad",
            ),
        ),
    ]
