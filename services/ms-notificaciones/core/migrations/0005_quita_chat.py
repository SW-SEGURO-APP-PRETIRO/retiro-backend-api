from django.db import migrations


class Migration(migrations.Migration):
    """El chat pasó a ms-chat (#43).

    Solo quita los modelos del estado de Django. Las tablas y lo que tengan siguen en la base:
    borrarlas no se puede deshacer y se hace aparte (ver README).
    """

    dependencies = [("core", "0004_notificacion_event_id_and_more")]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(name="LecturaMensajeChat"),
                migrations.DeleteModel(name="MensajeChat"),
                migrations.DeleteModel(name="SalaParticipante"),
                migrations.DeleteModel(name="SalaChat"),
            ],
        ),
    ]
