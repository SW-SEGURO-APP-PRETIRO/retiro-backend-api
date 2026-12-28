#!/bin/sh
set -eu

TLS_CERT_SRC="/run/secrets/sqlserver_tls_cert"
TLS_KEY_SRC="/run/secrets/sqlserver_tls_key"
TLS_DIR="/tmp/sqlserver-tls"

if [ ! -r "$TLS_CERT_SRC" ] || [ ! -r "$TLS_KEY_SRC" ]; then
    echo "sqlserver: faltan los secretos TLS en ${TLS_CERT_SRC} y ${TLS_KEY_SRC}." >&2
    exit 1
fi

install -d -m 0700 -o mssql -g mssql "$TLS_DIR"
install -m 0644 -o mssql -g mssql "$TLS_CERT_SRC" "${TLS_DIR}/sqlserver.pem"
install -m 0600 -o mssql -g mssql "$TLS_KEY_SRC" "${TLS_DIR}/sqlserver.key"

exec setpriv --reuid=mssql --regid=mssql --init-groups /opt/mssql/bin/launch_sqlservr.sh "$@"
