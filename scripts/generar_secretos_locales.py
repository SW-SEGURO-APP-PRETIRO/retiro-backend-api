#!/usr/bin/env python3
"""Genera llaves locales (JWT RS256, Fernet y HMAC) fuera del repositorio y de las imágenes Docker."""
from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys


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


def generar_secretos(output_dir: Path, *, force: bool = False) -> list[Path]:
    archivos = {
        "jwt_private": output_dir / "jwt_private.pem",
        "jwt_public": output_dir / "jwt_public.pem",
        "fernet": output_dir / "fernet.key",
        "hmac": output_dir / "hmac_autorizaciones.key",
    }

    existentes = [ruta for ruta in archivos.values() if ruta.exists()]
    if existentes and not force:
        lista = ", ".join(str(ruta) for ruta in existentes)
        raise FileExistsError(
            f"Ya existen archivos en el destino ({lista}). Usa --force para regenerarlos."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(output_dir, 0o700)

    _generar_par_rsa(archivos["jwt_private"], archivos["jwt_public"])
    fernet_key = base64.urlsafe_b64encode(os.urandom(32))
    hmac_key = secrets.token_hex(32).encode("ascii")
    _escribir_archivo(archivos["fernet"], fernet_key, 0o600)
    _escribir_archivo(archivos["hmac"], hmac_key, 0o600)

    return list(archivos.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera llaves locales JWT RS256, Fernet y HMAC sin imprimir su contenido."
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=Path("shared/keys"),
        help="Directorio de salida para las llaves (por defecto: ./shared/keys, ignorado por git y Docker).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Permite sobrescribir llaves existentes.",
    )
    args = parser.parse_args(argv)

    try:
        creados = generar_secretos(args.dir, force=args.force)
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
