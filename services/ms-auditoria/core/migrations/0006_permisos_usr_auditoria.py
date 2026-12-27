"""Fija permisos de mínimos privilegios sobre las tablas de auditoría en SQL Server (#38).

`usr_auditoria` ya no pertenece a `db_owner`: las migraciones corren con `usr_auditoria_migrator`,
y al terminar de crear `core_eventoauditoria` y `core_ultimoeventoconocido` esta migración aplica
explícitamente los `GRANT` y `DENY` por objeto:
- `core_eventoauditoria`: solo `SELECT` e `INSERT`; `DENY UPDATE, DELETE, ALTER` (bloquea `TRUNCATE`
  y cualquier intento de deshabilitar o borrar el trigger `trg_auditoria_inmutable`).
- `core_ultimoeventoconocido`: `SELECT`, `INSERT` y `UPDATE` (para actualizar el checkpoint);
  `DENY DELETE, ALTER` (bloquea `DELETE` y `TRUNCATE`).

En SQLite (pruebas unitarias) no realiza cambios.
"""
from django.db import migrations


def aplicar_permisos(apps, schema_editor):
    if schema_editor.connection.vendor != "microsoft":
        return
    schema_editor.execute(
        """
        IF DATABASE_PRINCIPAL_ID(N'usr_auditoria') IS NOT NULL
        BEGIN
            GRANT SELECT, INSERT ON OBJECT::[dbo].[core_eventoauditoria] TO [usr_auditoria];
            DENY UPDATE, DELETE, ALTER ON OBJECT::[dbo].[core_eventoauditoria] TO [usr_auditoria];
            GRANT SELECT, INSERT, UPDATE ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];
            DENY DELETE, ALTER ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];
        END;
        """
    )


def revertir_permisos(apps, schema_editor):
    if schema_editor.connection.vendor != "microsoft":
        return
    schema_editor.execute(
        """
        IF DATABASE_PRINCIPAL_ID(N'usr_auditoria') IS NOT NULL
        BEGIN
            REVOKE SELECT, INSERT, UPDATE, DELETE, ALTER ON OBJECT::[dbo].[core_eventoauditoria] FROM [usr_auditoria];
            REVOKE SELECT, INSERT, UPDATE, DELETE, ALTER ON OBJECT::[dbo].[core_ultimoeventoconocido] FROM [usr_auditoria];
        END;
        """
    )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0005_ultimoeventoconocido"),
    ]

    operations = [
        migrations.RunPython(aplicar_permisos, revertir_permisos),
    ]
