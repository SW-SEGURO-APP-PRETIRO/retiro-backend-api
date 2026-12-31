"""Borra de la base las tablas que dejó de usar Django en `0005_quita_chat` (#43).

El chat y la presencia ya están en `ms-chat` desde #42/#43; estas 4 tablas y sus
mensajes son datos huérfanos (nadie los lee ni los escribe desde que se quitó el
código del chat de este servicio). El equipo confirmó el borrado en el issue #44:
es irreversible, no hay forma de recuperar estos datos con un `migrate` hacia atrás.
"""
from django.db import migrations

# Orden de borrado: primero las tablas con llave foránea hacia otra de esta lista.
_TABLAS = [
    "core_lecturamensajechat",  # FK -> core_mensajechat
    "core_mensajechat",  # FK -> core_salachat
    "core_salaparticipante",  # FK -> core_salachat
    "core_salachat",
]


def _borrar(apps, schema_editor):
    for tabla in _TABLAS:
        schema_editor.execute(f"DROP TABLE IF EXISTS {tabla}")


def _irreversible(apps, schema_editor):
    raise RuntimeError(
        "No se puede deshacer: los datos de las tablas viejas del chat ya se borraron."
    )


class Migration(migrations.Migration):

    dependencies = [("core", "0005_quita_chat")]

    operations = [
        migrations.RunPython(_borrar, reverse_code=_irreversible),
    ]
