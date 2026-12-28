#!/bin/sh
set -eu

CA_CERT_PATH="${SQLSERVER_CA_CERT_PATH:-/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt}"
if [ -n "$CA_CERT_PATH" ] && [ -r "$CA_CERT_PATH" ]; then
    if [ "$CA_CERT_PATH" != "/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt" ]; then
        cp "$CA_CERT_PATH" /usr/local/share/ca-certificates/retiro-sqlserver-ca.crt
    fi
    update-ca-certificates --fresh >/dev/null
fi

exec "$@"
