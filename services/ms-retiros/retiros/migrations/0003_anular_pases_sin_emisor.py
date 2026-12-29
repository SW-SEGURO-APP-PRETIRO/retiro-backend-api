"""Anula los pases anteriores a guardar el emisor.

Su firma ya no cuadra (versión 2) y, si siguieran vigentes, impedirían emitir otro estático
del mismo cuidador. No se vuelven a firmar: no se da por buena una fila sin cuenta.
"""

from django.db import migrations


def anular_pases_sin_emisor(apps, schema_editor):
    PaseQR = apps.get_model("retiros", "PaseQR")
    SesionSalida = apps.get_model("retiros", "SesionSalida")
    sin_emisor = PaseQR.objects.filter(emisor_id__isnull=True)
    sesion_ids = list(sin_emisor.exclude(sesion_id=None).values_list("sesion_id", flat=True))
    if sesion_ids:
        SesionSalida.objects.filter(pk__in=sesion_ids, estado="VIGENTE").update(estado="ANULADA")
    sin_emisor.filter(estado="VIGENTE").update(estado="ANULADO")


class Migration(migrations.Migration):

    dependencies = [
        ("retiros", "0002_emisor_del_pase"),
    ]

    operations = [
        migrations.RunPython(anular_pases_sin_emisor, migrations.RunPython.noop),
    ]
