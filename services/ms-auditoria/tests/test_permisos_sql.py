"""Pruebas de la migración de mínimos privilegios para usr_auditoria en SQL Server (#38)."""
import importlib
from types import SimpleNamespace


migracion_0006 = importlib.import_module("core.migrations.0006_permisos_usr_auditoria")


class _FakeSchemaEditor:
    def __init__(self, vendor: str) -> None:
        self.connection = SimpleNamespace(vendor=vendor)
        self.sentencias: list[str] = []

    def execute(self, sql: str) -> None:
        self.sentencias.append(sql)


def test_migracion_permisos_aplica_deny_alter_update_delete_en_sqlserver():
    editor = _FakeSchemaEditor("microsoft")
    migracion_0006.aplicar_permisos(None, editor)

    assert len(editor.sentencias) == 1
    sql = editor.sentencias[0]
    assert "DATABASE_PRINCIPAL_ID(N'usr_auditoria') IS NOT NULL" in sql
    assert "GRANT SELECT, INSERT ON OBJECT::[dbo].[core_eventoauditoria] TO [usr_auditoria];" in sql
    assert "DENY UPDATE, DELETE, ALTER ON OBJECT::[dbo].[core_eventoauditoria] TO [usr_auditoria];" in sql
    assert "GRANT SELECT, INSERT, UPDATE ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];" in sql
    assert "DENY DELETE, ALTER ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];" in sql


def test_migracion_permisos_es_noop_en_sqlite_y_reversible_en_sqlserver():
    sqlite_editor = _FakeSchemaEditor("sqlite")
    migracion_0006.aplicar_permisos(None, sqlite_editor)
    migracion_0006.revertir_permisos(None, sqlite_editor)
    assert sqlite_editor.sentencias == []

    mssql_editor = _FakeSchemaEditor("microsoft")
    migracion_0006.revertir_permisos(None, mssql_editor)
    assert len(mssql_editor.sentencias) == 1
    assert "REVOKE SELECT, INSERT, UPDATE, DELETE, ALTER" in mssql_editor.sentencias[0]
