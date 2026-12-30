from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("retiros", "0006_aviso_pendiente"),
    ]

    operations = [
        migrations.AddField(
            model_name="avisopendiente",
            name="reclamado_en",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name="avisopendiente",
            name="detenido",
            field=models.BooleanField(default=False),
        ),
    ]
