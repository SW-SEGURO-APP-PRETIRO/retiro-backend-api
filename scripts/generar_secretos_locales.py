#!/usr/bin/env python3
"""Genera llaves locales (JWT RS256, Fernet, HMAC y TLS de SQL Server) fuera del repositorio y de las imágenes Docker."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile


def _escribir_archivo(path: Path, data: bytes, mode: int) -> None:
    path.write_bytes(data)
    if os.name == "posix":
        os.chmod(path, mode)


def _generar_par_rsa(private_path: Path, public_path: Path) -> None:
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
    except ImportError:
        openssl = shutil.which("openssl")
        if not openssl:
            raise RuntimeError(
                "No se encontró el paquete 'cryptography' ni el ejecutable 'openssl' para generar el par RSA."
            )
        subprocess.run(
            [
                openssl,
                "genpkey",
                "-algorithm",
                "RSA",
                "-pkeyopt",
                "rsa_keygen_bits:2048",
                "-out",
                str(private_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        subprocess.run(
            [
                openssl,
                "pkey",
                "-in",
                str(private_path),
                "-pubout",
                "-out",
                str(public_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        if os.name == "posix":
            os.chmod(private_path, 0o600)
            os.chmod(public_path, 0o644)
        return

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    _escribir_archivo(private_path, private_pem, 0o600)
    _escribir_archivo(public_path, public_pem, 0o644)


def _generar_tls_sqlserver_openssl(
    ca_cert_path: Path,
    ca_key_path: Path,
    server_cert_path: Path,
    server_key_path: Path,
    *,
    db_host: str = "sqlserver",
) -> None:
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError(
            "No se encontró el paquete 'cryptography' ni el ejecutable 'openssl' para generar certificados TLS de SQL Server."
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        ca_ext = tmp / "ca.cnf"
        ca_ext.write_text(
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = v3_ca\n"
            "prompt = no\n"
            "[dn]\n"
            "CN = Retiro Escolar Seguro SQL Server CA\n"
            "[v3_ca]\n"
            "basicConstraints = critical, CA:TRUE, pathlen:0\n"
            "keyUsage = critical, keyCertSign, cRLSign\n"
            "subjectKeyIdentifier = hash\n",
            encoding="utf-8",
        )
        srv_csr = tmp / "sqlserver.csr"
        srv_ext = tmp / "server.ext"
        san_entries = [f"DNS:{db_host}"]
        if db_host != "localhost":
            san_entries.append("DNS:localhost")
        srv_ext.write_text(
            "basicConstraints = critical, CA:FALSE\n"
            "keyUsage = critical, digitalSignature, keyEncipherment\n"
            "extendedKeyUsage = serverAuth\n"
            "subjectKeyIdentifier = hash\n"
            "authorityKeyIdentifier = keyid,issuer\n"
            f"subjectAltName = {','.join(san_entries)}\n",
            encoding="utf-8",
        )

        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "3650",
                "-config",
                str(ca_ext),
                "-keyout",
                str(ca_key_path),
                "-out",
                str(ca_cert_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        subprocess.run(
            [
                openssl,
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                f"/CN={db_host}",
                "-keyout",
                str(server_key_path),
                "-out",
                str(srv_csr),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        subprocess.run(
            [
                openssl,
                "x509",
                "-req",
                "-in",
                str(srv_csr),
                "-CA",
                str(ca_cert_path),
                "-CAkey",
                str(ca_key_path),
                "-CAcreateserial",
                "-CAserial",
                str(tmp / "ca.srl"),
                "-out",
                str(server_cert_path),
                "-days",
                "825",
                "-sha256",
                "-extfile",
                str(srv_ext),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    if os.name == "posix":
        os.chmod(ca_key_path, 0o600)
        os.chmod(ca_cert_path, 0o644)
        os.chmod(server_key_path, 0o600)
        os.chmod(server_cert_path, 0o644)


def _generar_tls_sqlserver(
    ca_cert_path: Path,
    ca_key_path: Path,
    server_cert_path: Path,
    server_key_path: Path,
    *,
    db_host: str = "sqlserver",
) -> None:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError:
        _generar_tls_sqlserver_openssl(
            ca_cert_path,
            ca_key_path,
            server_cert_path,
            server_key_path,
            db_host=db_host,
        )
        return

    ahora = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Retiro Escolar Seguro SQL Server CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_subject)
        .issuer_name(ca_subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - timedelta(minutes=5))
        .not_valid_after(ahora + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(private_key=ca_key, algorithm=hashes.SHA256())
    )

    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, db_host)])
    san_names = [x509.DNSName(db_host)]
    if db_host != "localhost":
        san_names.append(x509.DNSName("localhost"))

    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_subject)
        .issuer_name(ca_subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - timedelta(minutes=5))
        .not_valid_after(ahora + timedelta(days=825))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName(san_names), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(private_key=ca_key, algorithm=hashes.SHA256())
    )

    _escribir_archivo(
        ca_key_path,
        ca_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
        0o600,
    )
    _escribir_archivo(ca_cert_path, ca_cert.public_bytes(serialization.Encoding.PEM), 0o644)
    _escribir_archivo(
        server_key_path,
        server_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ),
        0o600,
    )
    _escribir_archivo(server_cert_path, server_cert.public_bytes(serialization.Encoding.PEM), 0o644)


def generar_secretos(output_dir: Path, *, force: bool = False, faltantes: bool = False) -> list[Path]:
    archivos = {
        "jwt_private": output_dir / "jwt_private.pem",
        "jwt_public": output_dir / "jwt_public.pem",
        "fernet": output_dir / "fernet.key",
        "hmac": output_dir / "hmac_autorizaciones.key",
        "hmac_pases": output_dir / "hmac_pases.key",
        "sqlserver_ca_cert": output_dir / "sqlserver_ca.pem",
        "sqlserver_ca_key": output_dir / "sqlserver_ca.key",
        "sqlserver_tls_cert": output_dir / "sqlserver.pem",
        "sqlserver_tls_key": output_dir / "sqlserver.key",
    }
    grupo_sqlserver_tls = {
        "sqlserver_ca_cert",
        "sqlserver_ca_key",
        "sqlserver_tls_cert",
        "sqlserver_tls_key",
    }

    existentes = [ruta for ruta in archivos.values() if ruta.exists()]
    if faltantes:
        # Una llave nueva no debe obligar a cambiar las demás: lo ya cifrado o firmado dejaría de servir.
        archivos = {nombre: ruta for nombre, ruta in archivos.items() if not ruta.exists()}
        if len({"jwt_private", "jwt_public"} & archivos.keys()) == 1:
            raise RuntimeError("Falta solo una mitad del par JWT; recupérala o regenera todo con --force.")
        faltantes_sql = grupo_sqlserver_tls & archivos.keys()
        if 0 < len(faltantes_sql) < len(grupo_sqlserver_tls):
            raise RuntimeError(
                "El conjunto TLS de SQL Server está incompleto (sqlserver_ca.pem, sqlserver_ca.key, "
                "sqlserver.pem, sqlserver.key); recupera los archivos faltantes o regenera con --force."
            )
    elif existentes and not force:
        lista = ", ".join(str(ruta) for ruta in existentes)
        raise FileExistsError(
            f"Ya existen archivos en el destino ({lista}). "
            "Usa --faltantes para crear solo los que faltan, o --force para regenerarlos todos."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(output_dir, 0o700)

    if "jwt_private" in archivos:
        _generar_par_rsa(archivos["jwt_private"], archivos["jwt_public"])
    if "fernet" in archivos:
        _escribir_archivo(archivos["fernet"], base64.urlsafe_b64encode(os.urandom(32)), 0o600)
    for nombre in ("hmac", "hmac_pases"):
        if nombre in archivos:
            _escribir_archivo(archivos[nombre], secrets.token_hex(32).encode("ascii"), 0o600)
    if grupo_sqlserver_tls <= archivos.keys():
        _generar_tls_sqlserver(
            archivos["sqlserver_ca_cert"],
            archivos["sqlserver_ca_key"],
            archivos["sqlserver_tls_cert"],
            archivos["sqlserver_tls_key"],
        )

    return list(archivos.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera llaves locales JWT RS256, Fernet, HMAC y TLS de SQL Server sin imprimir su contenido."
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=Path("shared/keys"),
        help="Directorio de salida para las llaves (por defecto: ./shared/keys, ignorado por git y Docker).",
    )
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument(
        "--force",
        action="store_true",
        help="Permite sobrescribir llaves existentes.",
    )
    modo.add_argument(
        "--faltantes",
        action="store_true",
        help="Crea solo las llaves que faltan y no toca las existentes.",
    )
    args = parser.parse_args(argv)

    try:
        creados = generar_secretos(args.dir, force=args.force, faltantes=args.faltantes)
    except FileExistsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"Error al generar secretos locales: {exc}", file=sys.stderr)
        return 1

    print("Archivos de secretos generados correctamente:")
    for ruta in creados:
        print(f" - {ruta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
