#!/bin/sh
set -eu

SQL_HOST="${DB_HOST:-sqlserver}"
SQL_PORT="${DB_PORT:-1433}"
SQLCMD_BIN="${SQLCMD_BIN:-/opt/mssql-tools18/bin/sqlcmd}"
SQL_INIT_FILE="${SQL_INIT_FILE:-/sql-init/init-databases.sql}"
SQL_INIT_MAX_RETRIES="${SQL_INIT_MAX_RETRIES:-15}"
SQL_INIT_RETRY_SLEEP="${SQL_INIT_RETRY_SLEEP:-2}"

DB_PASSWORD_VARS="
DB_AUTH_PASSWORD
DB_INSTITUCIONES_PASSWORD
DB_IDENTIDADES_PASSWORD
DB_ESTUDIANTES_PASSWORD
DB_CUIDADORES_PASSWORD
DB_RETIROS_PASSWORD
DB_NOTIFICACIONES_PASSWORD
DB_CHAT_PASSWORD
DB_AUDITORIA_PASSWORD
DB_AUDITORIA_MIGRATOR_PASSWORD
"

LF=$(printf '\n_')
LF=${LF%_}
CR=$(printf '\r')

validate_secret() {
    var_name="$1"
    raw_value="$2"

    if [ -z "$raw_value" ]; then
        echo "sql-init: la variable requerida '${var_name}' no esta definida o esta vacia." >&2
        exit 1
    fi

    case "$raw_value" in
        *"$LF"*|*"$CR"*)
            echo "sql-init: la variable '${var_name}' contiene saltos de linea no permitidos." >&2
            exit 1
            ;;
    esac
}

escape_sql_single_quotes() {
    rest="$1"
    _SQL_ESCAPED=""
    while :; do
        case "$rest" in
            *"'"*)
                before="${rest%%\'*}"
                _SQL_ESCAPED="${_SQL_ESCAPED}${before}''"
                rest="${rest#*\'}"
                ;;
            *)
                _SQL_ESCAPED="${_SQL_ESCAPED}${rest}"
                break
                ;;
        esac
    done
}

validate_secret "MSSQL_SA_PASSWORD" "${MSSQL_SA_PASSWORD:-}"

for var_name in $DB_PASSWORD_VARS; do
    eval "raw_value=\${$var_name:-}"
    validate_secret "$var_name" "$raw_value"
    escape_sql_single_quotes "$raw_value"
    export "$var_name=$_SQL_ESCAPED"
done

if [ ! -x "$SQLCMD_BIN" ]; then
    echo "sql-init: no se encontro un ejecutable sqlcmd valido en '${SQLCMD_BIN}'." >&2
    exit 1
fi

if [ ! -r "$SQL_INIT_FILE" ]; then
    echo "sql-init: no se puede leer el archivo SQL '${SQL_INIT_FILE}'." >&2
    exit 1
fi

export SQLCMDPASSWORD="$MSSQL_SA_PASSWORD"

attempt=1
while [ "$attempt" -le "$SQL_INIT_MAX_RETRIES" ]; do
    if "$SQLCMD_BIN" -C -b -S "${SQL_HOST},${SQL_PORT}" -U sa -Q "SELECT 1" >/dev/null 2>&1; then
        break
    fi

    if [ "$attempt" -eq "$SQL_INIT_MAX_RETRIES" ]; then
        echo "sql-init: SQL Server en ${SQL_HOST}:${SQL_PORT} no respondio tras ${SQL_INIT_MAX_RETRIES} intentos." >&2
        exit 1
    fi

    attempt=$((attempt + 1))
    sleep "$SQL_INIT_RETRY_SLEEP"
done

echo "sql-init: ejecutando inicializacion de 9 bases y 9 logins confinados..."
"$SQLCMD_BIN" -C -b -S "${SQL_HOST},${SQL_PORT}" -U sa -i "$SQL_INIT_FILE"
echo "sql-init: inicializacion completada correctamente."
