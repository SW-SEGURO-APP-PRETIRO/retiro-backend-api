from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SQL_INIT_DIR = REPO_ROOT / "sql-init"
INIT_SQL_PATH = SQL_INIT_DIR / "init-databases.sql"
RUN_INIT_PATH = SQL_INIT_DIR / "run-init.sh"
README_PATH = SQL_INIT_DIR / "README.md"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"
COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"
ARCH_DOC_PATH = REPO_ROOT / "docs" / "microservices-architecture.md"

EXPECTED_DATABASES = [
    ("db_auth", "usr_auth", "DB_AUTH_PASSWORD"),
    ("db_instituciones", "usr_instituciones", "DB_INSTITUCIONES_PASSWORD"),
    ("db_identidades", "usr_identidades", "DB_IDENTIDADES_PASSWORD"),
    ("db_estudiantes", "usr_estudiantes", "DB_ESTUDIANTES_PASSWORD"),
    ("db_cuidadores", "usr_cuidadores", "DB_CUIDADORES_PASSWORD"),
    ("db_retiros", "usr_retiros", "DB_RETIROS_PASSWORD"),
    ("db_notificaciones", "usr_notificaciones", "DB_NOTIFICACIONES_PASSWORD"),
    ("db_chat", "usr_chat", "DB_CHAT_PASSWORD"),
    ("db_auditoria", "usr_auditoria", "DB_AUDITORIA_PASSWORD"),
]

BASE_ENV_KEYS = {
    "MSSQL_SA_PASSWORD",
    "DB_HOST_PORT",
    "RABBITMQ_DEFAULT_USER",
    "RABBITMQ_DEFAULT_PASS",
    "MINIO_ROOT_USER",
    "MINIO_ROOT_PASSWORD",
    "GATEWAY_BIND_ADDRESS",
    "GATEWAY_HOST_PORT",
    "SQLSERVER_CA_CERT_FILE",
    "SQLSERVER_TLS_CERT_FILE",
    "SQLSERVER_TLS_KEY_FILE",
}


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, val = line.partition("=")
        assert sep == "=", f"Linea invalida en {path}: {raw_line!r}"
        values[key.strip()] = val.strip()
    return values


def _build_base_secret_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
        "MSSQL_SA_PASSWORD": "SaStrong!Local#2026",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "1433",
        "SQL_INIT_FILE": str(INIT_SQL_PATH),
        "SQL_INIT_MAX_RETRIES": "3",
        "SQL_INIT_RETRY_SLEEP": "0",
    }
    for idx, (_, _, var_name) in enumerate(EXPECTED_DATABASES, start=1):
        env[var_name] = f"LocalUnitSecret!{idx}Aa"
    env["DB_AUDITORIA_MIGRATOR_PASSWORD"] = "LocalUnitSecret!10Aa"
    return env


def _write_fake_sqlcmd(tmp_path: Path, behavior_script: str) -> Path:
    fake_bin = tmp_path / "sqlcmd"
    fake_bin.write_text(behavior_script, encoding="utf-8")
    fake_bin.chmod(fake_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return fake_bin


def test_init_sql_cubre_las_9_bases_y_9_logins_confinados():
    sql = INIT_SQL_PATH.read_text(encoding="utf-8")

    # Sin roles a nivel de servidor ni CRLF.
    assert "\r\n" not in sql
    assert not re.search(r"\bALTER\s+SERVER\s+ROLE\b", sql, re.IGNORECASE)
    assert "THROW 50001" in sql

    all_users = [usr for _, usr, _ in EXPECTED_DATABASES] + ["usr_auditoria_migrator"]

    # Las 9 bases se crean antes de cualquier bloque USE [db_...].
    first_db_use = re.search(r"USE\s+\[db_[a-z_]+\]\s*;", sql, re.IGNORECASE)
    assert first_db_use is not None
    create_phase = sql[: first_db_use.start()]

    assert "N'$' + N'(DB_AUDITORIA_MIGRATOR_PASSWORD)'" in sql
    assert "SUSER_ID(N'usr_auditoria_migrator')" in sql
    assert "CREATE LOGIN [usr_auditoria_migrator]" in sql
    assert "PASSWORD = N'$(DB_AUDITORIA_MIGRATOR_PASSWORD)'" in sql

    for db_name, usr_name, env_var in EXPECTED_DATABASES:
        assert f"N'$' + N'({env_var})'" in sql
        assert f"CREATE DATABASE [{db_name}]" in create_phase
        assert f"SUSER_ID(N'{usr_name}')" in sql
        assert f"CREATE LOGIN [{usr_name}]" in sql
        assert f"PASSWORD = N'$({env_var})'" in sql
        assert f"DEFAULT_DATABASE = [{db_name}]" in sql

        section_match = re.search(
            rf"USE\s+\[{re.escape(db_name)}\]\s*;\s*GO\s*\n(.*?)(?=\nGO\b|\Z)",
            sql,
            re.DOTALL | re.IGNORECASE,
        )
        assert section_match is not None, f"Falta bloque confinado USE [{db_name}]"
        section = section_match.group(1)

        assert f"CREATE USER [{usr_name}] FOR LOGIN [{usr_name}]" in section
        assert "REVOKE CONNECT FROM [guest]" in section

        if db_name == "db_auditoria":
            # #38: usr_auditoria nunca debe ser db_owner (impide TRUNCATE y DROP TRIGGER).
            assert "ALTER ROLE [db_owner] ADD MEMBER [usr_auditoria]" not in section
            assert "ALTER ROLE [db_owner] DROP MEMBER [usr_auditoria]" in section
            assert "GRANT SELECT, INSERT ON SCHEMA::[dbo] TO [usr_auditoria];" in section
            assert "DENY UPDATE, DELETE, ALTER ON OBJECT::[dbo].[core_eventoauditoria] TO [usr_auditoria];" in section
            assert "GRANT UPDATE ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];" in section
            assert "DENY DELETE, ALTER ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];" in section
            assert "CREATE USER [usr_auditoria_migrator] FOR LOGIN [usr_auditoria_migrator]" in section
            assert "ALTER ROLE [db_owner] ADD MEMBER [usr_auditoria_migrator]" in section
            allowed_in_section = {usr_name, "usr_auditoria_migrator"}
        else:
            assert f"ALTER ROLE [db_owner] ADD MEMBER [{usr_name}]" in section
            allowed_in_section = {usr_name}

        for other_user in all_users:
            if other_user not in allowed_in_section:
                assert other_user not in section, (
                    f"El usuario {other_user} no debe aparecer dentro de {db_name}"
                )


def test_sin_contrasenas_del_documento_de_arquitectura():
    arch_text = ARCH_DOC_PATH.read_text(encoding="utf-8")
    forbidden_passwords = set(
        re.findall(
            r"CREATE\s+LOGIN\s+usr_[a-z_]+\s+WITH\s+PASSWORD\s*=\s*'([^']+)'",
            arch_text,
            flags=re.IGNORECASE,
        )
    )
    assert len(forbidden_passwords) == 9, "No se detectaron las 9 claves de ejemplo en arquitectura"

    checked_files = [
        INIT_SQL_PATH,
        RUN_INIT_PATH,
        README_PATH,
        ENV_EXAMPLE_PATH,
        COMPOSE_PATH,
    ]
    for target_file in checked_files:
        content = target_file.read_text(encoding="utf-8")
        for forbidden in forbidden_passwords:
            assert forbidden not in content, (
                f"{target_file.relative_to(REPO_ROOT)} no debe copiar contrasenas de ejemplo de arquitectura"
            )


def test_env_example_define_todas_las_variables_y_cumple_politica_sqlserver():
    env_map = _parse_env_file(ENV_EXAMPLE_PATH)
    expected_db_vars = [var for _, _, var in EXPECTED_DATABASES] + ["DB_AUDITORIA_MIGRATOR_PASSWORD"]

    for key in BASE_ENV_KEYS | set(expected_db_vars):
        assert key in env_map, f"Falta {key} en .env.example"
        assert env_map[key], f"{key} no puede estar vacio en .env.example"

    seen_passwords: list[str] = []
    for var_name in ["MSSQL_SA_PASSWORD", *expected_db_vars]:
        pwd = env_map[var_name]
        assert len(pwd) >= 8, f"{var_name} debe tener al menos 8 caracteres"
        assert any(c.isupper() for c in pwd), f"{var_name} requiere mayuscula"
        assert any(c.islower() for c in pwd), f"{var_name} requiere minuscula"
        assert any(c.isdigit() for c in pwd), f"{var_name} requiere digito"
        assert any(not c.isalnum() for c in pwd), f"{var_name} requiere simbolo"
        seen_passwords.append(pwd)

    assert len(set(seen_passwords)) == len(seen_passwords), (
        "Cada variable de contrasena en .env.example debe tener un valor distinto"
    )


def test_run_init_sh_escapa_comillas_y_no_expone_secretos_en_argv_ni_logs(tmp_path):
    assert "\r\n" not in RUN_INIT_PATH.read_text(encoding="utf-8")
    syntax_check = subprocess.run(
        ["/bin/sh", "-n", str(RUN_INIT_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax_check.returncode == 0, syntax_check.stderr

    capture_file = tmp_path / "captured.json"
    all_db_vars = [v for _, _, v in EXPECTED_DATABASES] + ["DB_AUDITORIA_MIGRATOR_PASSWORD"]
    fake_sqlcmd = _write_fake_sqlcmd(
        tmp_path,
        f"""#!/usr/bin/env python3
import json, os, sys
entry = {{
    "argv": sys.argv[1:],
    "SQLCMDPASSWORD": os.environ.get("SQLCMDPASSWORD"),
    "vars": {{k: os.environ.get(k) for k in {json.dumps(all_db_vars)}}},
}}
log_path = {json.dumps(str(capture_file))}
entries = json.loads(open(log_path, encoding="utf-8").read()) if os.path.exists(log_path) else []
entries.append(entry)
with open(log_path, "w", encoding="utf-8") as f:
    json.dump(entries, f)
sys.exit(0)
""",
    )

    env = _build_base_secret_env()
    env["SQLCMD_BIN"] = str(fake_sqlcmd)
    env["MSSQL_SA_PASSWORD"] = "Sa'With\"$Special$(id)`uname`;1!"
    special_passwords = {
        "DB_AUTH_PASSWORD": "Pa'ss\"With$1!Aa",
        "DB_INSTITUCIONES_PASSWORD": "$(whoami)'Inst#2Bb",
        "DB_IDENTIDADES_PASSWORD": "`id`;Ident'Pass3!Cc",
        "DB_ESTUDIANTES_PASSWORD": "Est'u dia$nte4!Dd",
        "DB_CUIDADORES_PASSWORD": "Cuid''TwoQuotes5!Ee",
        "DB_RETIROS_PASSWORD": "Ret'iro;DROP TABLE;6!Ff",
        "DB_NOTIFICACIONES_PASSWORD": "Notif\"Quote'7!Gg",
        "DB_CHAT_PASSWORD": "Chat\\Backslash'8!Hh",
        "DB_AUDITORIA_PASSWORD": "Audit'Trail$VAR9!Ii",
        "DB_AUDITORIA_MIGRATOR_PASSWORD": "Audit'Migrator$10!Jj",
    }
    env.update(special_passwords)

    result = subprocess.run(
        ["/bin/sh", str(RUN_INIT_PATH)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    combined_output = result.stdout + "\n" + result.stderr
    assert env["MSSQL_SA_PASSWORD"] not in combined_output
    for raw_secret in special_passwords.values():
        assert raw_secret not in combined_output
        assert raw_secret.replace("'", "''") not in combined_output

    invocations = json.loads(capture_file.read_text(encoding="utf-8"))
    assert len(invocations) == 2  # SELECT 1 + -i init-databases.sql

    for call in invocations:
        argv_str = " ".join(call["argv"])
        assert "-P" not in call["argv"]
        assert env["MSSQL_SA_PASSWORD"] not in argv_str
        assert call["SQLCMDPASSWORD"] == env["MSSQL_SA_PASSWORD"]
        for var_name, raw_secret in special_passwords.items():
            assert raw_secret not in argv_str
            assert call["vars"][var_name] == raw_secret.replace("'", "''")


@pytest.mark.parametrize(
    "missing_var",
    ["MSSQL_SA_PASSWORD", "DB_AUTH_PASSWORD", "DB_AUDITORIA_PASSWORD", "DB_AUDITORIA_MIGRATOR_PASSWORD"],
)
def test_run_init_sh_falla_si_falta_variable(tmp_path, missing_var):
    fake_sqlcmd = _write_fake_sqlcmd(tmp_path, "#!/bin/sh\nexit 0\n")
    env = _build_base_secret_env()
    env["SQLCMD_BIN"] = str(fake_sqlcmd)
    env.pop(missing_var)

    result = subprocess.run(
        ["/bin/sh", str(RUN_INIT_PATH)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert missing_var in result.stderr
    for var_name, secret in env.items():
        if var_name.endswith("_PASSWORD"):
            assert secret not in result.stdout + result.stderr


@pytest.mark.parametrize("bad_char", ["\n", "\r"])
def test_run_init_sh_rechaza_saltos_de_linea_en_claves(tmp_path, bad_char):
    fake_sqlcmd = _write_fake_sqlcmd(tmp_path, "#!/bin/sh\nexit 0\n")
    env = _build_base_secret_env()
    env["SQLCMD_BIN"] = str(fake_sqlcmd)
    env["DB_RETIROS_PASSWORD"] = f"Before{bad_char}After1!Aa"

    result = subprocess.run(
        ["/bin/sh", str(RUN_INIT_PATH)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "DB_RETIROS_PASSWORD" in result.stderr
    assert "Before" not in result.stderr
    assert "After1!Aa" not in result.stderr


def test_run_init_sh_reintenta_espera_y_propaga_error_de_sqlcmd(tmp_path):
    counter_file = tmp_path / "count.txt"
    fake_sqlcmd = _write_fake_sqlcmd(
        tmp_path,
        f"""#!/usr/bin/env python3
import os, sys
counter_path = {json.dumps(str(counter_file))}
count = int(open(counter_path).read()) if os.path.exists(counter_path) else 0
count += 1
open(counter_path, "w").write(str(count))
if "-Q" in sys.argv and count < 3:
    sys.exit(1)
if "-i" in sys.argv and os.environ.get("SIMULATE_INIT_FAIL") == "1":
    sys.stderr.write("simulated SQL error\\n")
    sys.exit(42)
sys.exit(0)
""",
    )

    env = _build_base_secret_env()
    env["SQLCMD_BIN"] = str(fake_sqlcmd)
    env["SQL_INIT_MAX_RETRIES"] = "4"
    env["SQL_INIT_RETRY_SLEEP"] = "0"

    ok = subprocess.run(["/bin/sh", str(RUN_INIT_PATH)], env=env, capture_output=True, text=True, check=False)
    assert ok.returncode == 0
    assert int(counter_file.read_text()) == 4  # 3 checks SELECT 1 + 1 init

    counter_file.unlink()
    env_timeout = dict(env, SQL_INIT_MAX_RETRIES="2")
    timeout = subprocess.run(
        ["/bin/sh", str(RUN_INIT_PATH)], env=env_timeout, capture_output=True, text=True, check=False
    )
    assert timeout.returncode != 0
    assert int(counter_file.read_text()) == 2

    counter_file.unlink()
    env_sql_fail = dict(env, SIMULATE_INIT_FAIL="1")
    sql_fail = subprocess.run(
        ["/bin/sh", str(RUN_INIT_PATH)], env=env_sql_fail, capture_output=True, text=True, check=False
    )
    assert sql_fail.returncode == 42


def test_docker_compose_config_valido_con_env_example_y_fail_closed_sin_claves(tmp_path):
    raw_compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    assert "x-django-healthcheck" in raw_compose
    assert "x-django-service-base" in raw_compose
    assert "x-django-worker-base" in raw_compose

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k != "MSSQL_SA_PASSWORD" and not k.startswith("DB_")
    }

    res = subprocess.run(
        ["docker", "compose", "--env-file", str(ENV_EXAMPLE_PATH), "config"],
        cwd=REPO_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    parsed = yaml.safe_load(res.stdout)
    services = parsed["services"]

    sqlserver_hc = " ".join(services["sqlserver"]["healthcheck"]["test"])
    assert "SQLCMDPASSWORD=" in sqlserver_hc
    assert " -P " not in sqlserver_hc

    sql_init = services["sql-init"]
    assert sql_init["depends_on"]["sqlserver"]["condition"] == "service_healthy"
    assert sql_init["restart"] == "no"
    assert sql_init["entrypoint"] == ["/bin/sh", "/sql-init/run-init.sh"]

    volumes = sql_init["volumes"]
    assert any(
        isinstance(vol, dict)
        and vol.get("target") == "/sql-init"
        and vol.get("read_only") is True
        and Path(vol.get("source", "")).resolve() == SQL_INIT_DIR.resolve()
        for vol in volumes
    ), f"Volumen ./sql-init:/sql-init:ro esperado en {volumes!r}"

    init_env = sql_init["environment"]
    assert "MSSQL_SA_PASSWORD" in init_env
    for _, _, var_name in EXPECTED_DATABASES:
        assert var_name in init_env

    # Fail-closed cuando falta una clave requerida en el env-file.
    incomplete_env_file = tmp_path / ".env.missing"
    lines = [
        line
        for line in ENV_EXAMPLE_PATH.read_text(encoding="utf-8").splitlines()
        if not line.startswith("DB_AUTH_PASSWORD=")
    ]
    incomplete_env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res_missing = subprocess.run(
        ["docker", "compose", "--env-file", str(incomplete_env_file), "config"],
        cwd=REPO_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_missing.returncode != 0
    assert "DB_AUTH_PASSWORD" in res_missing.stderr


def _clean_compose_env() -> dict[str, str]:
    prefixes = (
        "MSSQL_SA_PASSWORD",
        "DB_",
        "REDIS_",
        "RABBITMQ_",
        "MINIO_",
        "JWT_",
        "HMAC_",
        "FERNET_",
        "MS_",
        "INTERNAL_",
        "GATEWAY_",
        "SQLSERVER_",
    )
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(prefixes)
    }


def _resolve_compose_config(extra_args: list[str] | None = None, env: dict[str, str] | None = None) -> dict:
    cmd = ["docker", "compose", *(extra_args or []), "--env-file", str(ENV_EXAMPLE_PATH), "config"]
    res = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env if env is not None else _clean_compose_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    return yaml.safe_load(res.stdout)


def test_compose_termina_en_salto_de_linea():
    assert COMPOSE_PATH.read_bytes().endswith(b"\n")


def test_gitignore_excluye_llaves_y_secretos():
    entries = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert {"shared/keys/", "secrets/", "*.pem", "*.key"}.issubset(entries)


def test_compose_redes_internas_sin_puertos_redis_auth_y_secretos(tmp_path):
    clean_env = _clean_compose_env()
    parsed = _resolve_compose_config(env=clean_env)

    networks = parsed["networks"]
    assert networks["backend_internal"]["internal"] is True
    assert not networks["edge"].get("internal", False)

    services = parsed["services"]
    for internal_svc in ("sqlserver", "sql-init", "redis", "rabbitmq", "minio", "minio-init"):
        svc = services[internal_svc]
        assert set(svc["networks"].keys()) == {"backend_internal"}, (
            f"{internal_svc} debe pertenecer únicamente a backend_internal"
        )
        assert not svc.get("ports"), f"{internal_svc} no debe publicar puertos en docker-compose.yml"

    minio_svc = services["minio"]
    assert minio_svc["image"].startswith("pgsty/silo:RELEASE.")
    assert not minio_svc["image"].endswith(":latest")
    assert minio_svc["environment"]["MINIO_REGION_NAME"] == "us-east-1"
    minio_hc = " ".join(minio_svc["healthcheck"]["test"])
    assert "silo healthcheck" in minio_hc
    assert "ready" in minio_hc

    minio_init = services["minio-init"]
    assert minio_init["image"] == minio_svc["image"]
    assert minio_init["restart"] == "no"
    assert minio_init["depends_on"]["minio"]["condition"] == "service_healthy"
    assert "MC_HOST_local" in minio_init["environment"]
    assert "MINIO_REGION" in minio_init["environment"]
    assert "MINIO_BUCKET_DOCUMENTOS" in minio_init["environment"]
    assert "MINIO_BUCKET_EVIDENCIAS" in minio_init["environment"]
    assert "MINIO_ROOT_PASSWORD" not in " ".join(minio_init["entrypoint"])

    gateway = services["gateway"]
    assert set(gateway["networks"].keys()) == {"edge", "backend_internal"}
    assert len(gateway["ports"]) == 1
    assert gateway["ports"][0]["host_ip"] == "127.0.0.1"

    redis_svc = services["redis"]
    redis_cmd = " ".join(redis_svc["command"])
    assert "--requirepass" not in redis_cmd
    assert "/tmp/redis.conf" in redis_cmd
    assert "exec redis-server" in redis_cmd
    assert "REDIS_PASSWORD" in redis_svc["environment"]
    redis_hc = " ".join(redis_svc["healthcheck"]["test"])
    assert "REDISCLI_AUTH=" in redis_hc

    assert "redis_data" in parsed["volumes"]
    assert "rabbitmq_data" in parsed["volumes"]

    raw_compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    env_base = raw_compose["x-django-env-base"]
    assert env_base["JWT_PUBLIC_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert "REDIS_URL" in env_base
    assert "RABBITMQ_URL" in env_base
    for secret_name in ("jwt_public_key", "jwt_private_key", "hmac_autorizaciones_key", "hmac_pases_key", "fernet_key"):
        assert secret_name in raw_compose["secrets"], f"Falta secreto top-level {secret_name}"
    for anchor_name in ("x-django-service-base", "x-django-worker-base"):
        assert raw_compose[anchor_name]["networks"] == ["backend_internal"]
        assert raw_compose[anchor_name]["secrets"] == ["jwt_public_key"]
        assert raw_compose[anchor_name]["environment"] == env_base

    # Verifica un Compose efímero que herede *django-service-base con secretos adicionales.
    merged = tmp_path / "docker-compose.merged.yml"
    compose_lines = COMPOSE_PATH.read_text(encoding="utf-8").splitlines()
    insert_idx = next(i for i, line in enumerate(compose_lines) if line.startswith("volumes:"))
    compose_lines[insert_idx:insert_idx] = [
        "  ejemplo-cuidadores:",
        "    <<: *django-service-base",
        "    image: python:3.12-slim",
        "    secrets:",
        "      - jwt_public_key",
        "      - fernet_key",
        "      - hmac_autorizaciones_key",
    ]
    merged.write_text("\n".join(compose_lines) + "\n", encoding="utf-8")
    parsed_merged = _resolve_compose_config(
        extra_args=["--project-directory", str(REPO_ROOT), "-f", str(merged)],
        env=clean_env,
    )
    for secret_name in ("jwt_public_key", "fernet_key", "hmac_autorizaciones_key"):
        assert secret_name in parsed_merged["secrets"], f"Falta secreto resuelto {secret_name}"
    svc_ej = parsed_merged["services"]["ejemplo-cuidadores"]
    assert set(svc_ej["networks"].keys()) == {"backend_internal"}
    assert svc_ej["environment"]["JWT_PUBLIC_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert [s["source"] for s in svc_ej["secrets"]] == [
        "jwt_public_key",
        "fernet_key",
        "hmac_autorizaciones_key",
    ]


def test_redis_command_carga_requirepass_desde_archivo_sin_argv(tmp_path):
    parsed = _resolve_compose_config()
    # docker compose config re-emite $$ para que su salida siga siendo un Compose válido;
    # al arrancar el contenedor, Compose convierte $$ en $.
    redis_cmd = [part.replace("$$", "$") for part in parsed["services"]["redis"]["command"]]
    assert any("$" in part for part in redis_cmd)
    assert all("$$" not in part for part in redis_cmd)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture_file = tmp_path / "redis_argv.json"
    stub = bin_dir / "redis-server"
    stub.write_text(
        f"""#!/usr/bin/env python3
import json, os, stat, sys
conf_path = sys.argv[1]
mode = stat.S_IMODE(os.stat(conf_path).st_mode)
content = open(conf_path, encoding="utf-8").read()
with open({json.dumps(str(capture_file))}, "w", encoding="utf-8") as fh:
    json.dump({{"argv": sys.argv[1:], "mode": mode, "content": content}}, fh)
""",
        encoding="utf-8",
    )
    stub.chmod(0o755)

    secret_password = r'Pass"With\Quote1_'
    conf_path = tmp_path / "redis.conf"
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "REDIS_PASSWORD": secret_password,
        "REDIS_CONF_PATH": str(conf_path),
    }
    res = subprocess.run(redis_cmd, env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr

    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    assert captured["argv"] == [str(conf_path)]
    assert secret_password not in " ".join(captured["argv"])
    assert captured["mode"] == 0o600
    assert "dir /data\n" in captured["content"]
    assert "appendonly yes\n" in captured["content"]
    assert r'requirepass "Pass\"With\\Quote1_"' in captured["content"]


def test_minio_init_crea_buckets_sin_secretos_en_argv(tmp_path):
    parsed = _resolve_compose_config()
    minio_init = parsed["services"]["minio-init"]
    entrypoint = [part.replace("$$", "$") for part in minio_init["entrypoint"]]

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls_file = tmp_path / "mc_calls.json"
    stub = bin_dir / "mc"
    stub.write_text(
        f"""#!/usr/bin/env python3
import json, os, sys
path = {json.dumps(str(calls_file))}
entries = json.loads(open(path, encoding="utf-8").read()) if os.path.exists(path) else []
entries.append({{"argv": sys.argv[1:], "has_mc_host": bool(os.environ.get("MC_HOST_local"))}})
with open(path, "w", encoding="utf-8") as fh:
    json.dump(entries, fh)
""",
        encoding="utf-8",
    )
    stub.chmod(0o755)

    fake_secret = "SuperSecretMinioPassword99!"
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "MC_HOST_local": f"http://local_minio:{fake_secret}@minio:9000",
        "MINIO_REGION": "us-east-1",
        "MINIO_BUCKET_DOCUMENTOS": "documentos-identidad",
        "MINIO_BUCKET_EVIDENCIAS": "evidencias-retiro",
    }
    res = subprocess.run(entrypoint, env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr

    calls = json.loads(calls_file.read_text(encoding="utf-8"))
    for call in calls:
        assert call["has_mc_host"] is True
        assert fake_secret not in " ".join(call["argv"])
    assert ["mb", "--ignore-existing", "--region", "us-east-1", "local/documentos-identidad"] in [
        c["argv"] for c in calls
    ]
    assert ["mb", "--ignore-existing", "--region", "us-east-1", "local/evidencias-retiro"] in [
        c["argv"] for c in calls
    ]


@pytest.mark.parametrize("missing_var", ["REDIS_PASSWORD", "JWT_PUBLIC_KEY_FILE"])
def test_compose_fail_closed_sin_redis_password_o_llaves(tmp_path, missing_var):
    clean_env = _clean_compose_env()
    env_file = tmp_path / f".env.no-{missing_var}"
    lines = [
        line
        for line in ENV_EXAMPLE_PATH.read_text(encoding="utf-8").splitlines()
        if not line.startswith(f"{missing_var}=")
    ]
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = subprocess.run(
        ["docker", "compose", "--env-file", str(env_file), "config"],
        cwd=REPO_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert missing_var in res.stderr


def test_compose_local_tools_overlay_solo_expone_loopback():
    clean_env = _clean_compose_env()
    parsed = _resolve_compose_config(
        extra_args=["-f", "docker-compose.yml", "-f", "docker-compose.local-tools.yml"],
        env=clean_env,
    )
    for svc_name in ("sqlserver", "rabbitmq", "minio", "gateway"):
        ports = parsed["services"][svc_name].get("ports", [])
        assert ports, f"{svc_name} debe exponer puerto en local-tools overlay"
        for port_cfg in ports:
            assert port_cfg["host_ip"] == "127.0.0.1", (
                f"Puerto de {svc_name} debe quedar en loopback 127.0.0.1: {port_cfg!r}"
            )

    override_env = dict(
        clean_env,
        DB_HOST_PORT="15433",
        RABBITMQ_MGMT_HOST_PORT="25672",
        MINIO_CONSOLE_HOST_PORT="29001",
    )
    parsed_custom = _resolve_compose_config(
        extra_args=["-f", "docker-compose.yml", "-f", "docker-compose.local-tools.yml"],
        env=override_env,
    )
    assert parsed_custom["services"]["sqlserver"]["ports"][0]["published"] == "15433"
    assert parsed_custom["services"]["rabbitmq"]["ports"][0]["published"] == "25672"
    assert parsed_custom["services"]["minio"]["ports"][0]["published"] == "29001"


def test_dockerignore_excluye_llaves_y_secretos():
    entries = {
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert {"shared/keys", "secrets", "*.pem", "*.key"}.issubset(entries)


def test_servicios_base_env_example_alineados_con_compose_y_secretos():
    for rel_path in (
        "services/_plantilla/.env.example",
        "services/ms-auditoria/.env.example",
        "services/ms-notificaciones/.env.example",
        "services/ms-chat/.env.example",
    ):
        env_map = _parse_env_file(REPO_ROOT / rel_path)
        assert env_map["JWT_PUBLIC_KEY_PATH"] == "/run/secrets/jwt_public_key"
        assert "/app/shared/keys/" not in env_map["JWT_PUBLIC_KEY_PATH"]
        assert "guest:guest" not in env_map["RABBITMQ_URL"]
        assert not env_map["REDIS_URL"].startswith("redis://redis:")
        assert env_map["REDIS_URL"].startswith("redis://:")


def test_generar_secretos_locales_genera_llaves_validas_sin_imprimir_secretos(tmp_path):
    import jwt
    from cryptography import x509
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.asymmetric import padding

    script = REPO_ROOT / "scripts" / "generar_secretos_locales.py"
    target_dir = tmp_path / "keys"

    res = subprocess.run(
        [os.sys.executable, str(script), "--dir", str(target_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    private_pem = (target_dir / "jwt_private.pem").read_bytes()
    public_pem = (target_dir / "jwt_public.pem").read_bytes()
    fernet_key = (target_dir / "fernet.key").read_bytes().strip()
    hmac_key = (target_dir / "hmac_autorizaciones.key").read_bytes().strip()
    sql_ca_cert_pem = (target_dir / "sqlserver_ca.pem").read_bytes()
    sql_ca_key_pem = (target_dir / "sqlserver_ca.key").read_bytes()
    sql_srv_cert_pem = (target_dir / "sqlserver.pem").read_bytes()
    sql_srv_key_pem = (target_dir / "sqlserver.key").read_bytes()

    assert len(hmac_key) >= 32
    assert b"BEGIN PRIVATE KEY" in private_pem
    assert b"BEGIN PUBLIC KEY" in public_pem
    assert b"BEGIN CERTIFICATE" in sql_ca_cert_pem
    assert b"BEGIN CERTIFICATE" in sql_srv_cert_pem
    assert b"BEGIN PRIVATE KEY" in sql_ca_key_pem
    assert b"BEGIN PRIVATE KEY" in sql_srv_key_pem

    # Ningún valor secreto debe aparecer en stdout ni stderr.
    combined = res.stdout + "\n" + res.stderr
    assert private_pem.decode("utf-8") not in combined
    assert fernet_key.decode("utf-8") not in combined
    assert hmac_key.decode("utf-8") not in combined
    assert sql_ca_key_pem.decode("utf-8") not in combined
    assert sql_srv_key_pem.decode("utf-8") not in combined

    # Par RSA válido para RS256.
    token = jwt.encode({"sub": "1", "rol": "ADMIN_SISTEMA"}, private_pem, algorithm="RS256")
    decoded = jwt.decode(token, public_pem, algorithms=["RS256"])
    assert decoded["sub"] == "1"

    # Llave Fernet válida para cifrar/descifrar.
    cipher = Fernet(fernet_key)
    assert cipher.decrypt(cipher.encrypt(b"evidencia")) == b"evidencia"

    # Certificado de SQL Server firmado por la CA del proyecto con SAN=sqlserver.
    ca_cert = x509.load_pem_x509_certificate(sql_ca_cert_pem)
    srv_cert = x509.load_pem_x509_certificate(sql_srv_cert_pem)
    assert ca_cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    assert srv_cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    assert srv_cert.issuer == ca_cert.subject
    san_dns = srv_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(
        x509.DNSName
    )
    assert "sqlserver" in san_dns
    ca_cert.public_key().verify(
        srv_cert.signature,
        srv_cert.tbs_certificate_bytes,
        padding.PKCS1v15(),
        srv_cert.signature_hash_algorithm,
    )

    # Sin --force no sobrescribe archivos existentes.
    res_exists = subprocess.run(
        [os.sys.executable, str(script), "--dir", str(target_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_exists.returncode != 0


def test_generar_secretos_locales_faltantes_no_toca_las_llaves_existentes(tmp_path):
    script = REPO_ROOT / "scripts" / "generar_secretos_locales.py"

    def generar(*extra):
        return subprocess.run(
            [os.sys.executable, str(script), "--dir", str(tmp_path), *extra],
            capture_output=True,
            text=True,
            check=False,
        )

    assert generar().returncode == 0
    antes = {ruta.name: ruta.read_bytes() for ruta in tmp_path.iterdir()}
    assert len(antes) == 9
    assert antes["hmac_pases.key"] != antes["hmac_autorizaciones.key"]
    assert len(antes["hmac_pases.key"]) >= 32

    (tmp_path / "hmac_pases.key").unlink()
    res = generar("--faltantes")
    assert res.returncode == 0, res.stderr
    despues = {ruta.name: ruta.read_bytes() for ruta in tmp_path.iterdir()}
    nueva = despues.pop("hmac_pases.key")
    assert nueva != antes.pop("hmac_pases.key")
    assert despues == antes
    assert nueva.decode() not in res.stdout + res.stderr

    # Si falta todo el bloque TLS de SQL Server, --faltantes lo crea sin tocar el resto.
    tls_files = ("sqlserver_ca.pem", "sqlserver_ca.key", "sqlserver.pem", "sqlserver.key")
    previos_no_tls = {k: v for k, v in despues.items() if k not in tls_files}
    for nombre in tls_files:
        (tmp_path / nombre).unlink()
    res_tls = generar("--faltantes")
    assert res_tls.returncode == 0, res_tls.stderr
    for nombre, contenido in previos_no_tls.items():
        assert (tmp_path / nombre).read_bytes() == contenido
    for nombre in tls_files:
        assert (tmp_path / nombre).exists()

    # Conjunto TLS incompleto debe fallar en --faltantes.
    (tmp_path / "sqlserver.key").unlink()
    assert generar("--faltantes").returncode != 0
    assert not (tmp_path / "sqlserver.key").exists()

    # Media pareja JWT: generar la otra mitad dejaría dos llaves que no corresponden.
    (tmp_path / "jwt_public.pem").unlink()
    assert generar("--faltantes").returncode != 0
    assert not (tmp_path / "jwt_public.pem").exists()


def test_sql_init_readme_usa_env_base_y_variables_documentadas():
    readme = README_PATH.read_text(encoding="utf-8")
    env_map = _parse_env_file(ENV_EXAMPLE_PATH)
    assert "gunicorn" not in readme
    assert "python manage.py runserver 0.0.0.0:8000" not in readme
    assert "<<: *django-env-base" in readme
    assert "JWT_PUBLIC_KEY_PATH" in readme
    assert "/run/secrets/jwt_public_key" in readme

    referenced_vars = set(re.findall(r"\$\{([A-Z0-9_]+):\?", readme))
    assert referenced_vars, "El README debe documentar variables obligatorias ${VAR:?...}"
    missing = referenced_vars - set(env_map.keys())
    assert not missing, f"Variables obligatorias en sql-init/README.md ausentes en .env.example: {sorted(missing)}"


def test_dockerfiles_plantilla_instituciones_estudiantes_sin_apt_key():
    for rel_path in (
        "services/_plantilla/Dockerfile",
        "services/ms-instituciones/Dockerfile",
        "services/ms-estudiantes/Dockerfile",
    ):
        content = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert content.startswith("FROM python:3.12-slim-bookworm\n"), rel_path
        assert "apt-key" not in content, f"{rel_path} no debe usar apt-key"
        assert "/usr/share/keyrings/microsoft-prod.gpg" in content, rel_path
        assert "msodbcsql18" in content, rel_path


def test_compose_registra_ms_instituciones_y_ms_estudiantes():
    parsed = _resolve_compose_config()
    services = parsed["services"]

    inst = services["ms-instituciones"]
    assert set(inst["networks"].keys()) == {"backend_internal"}
    assert not inst.get("ports")
    assert inst["environment"]["SERVICE_NAME"] == "ms-instituciones"
    assert inst["environment"]["DB_NAME"] == "db_instituciones"
    assert inst["environment"]["DB_USER"] == "usr_instituciones"
    assert inst["environment"]["JWT_PUBLIC_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert inst["environment"]["MS_AUTH_URL"] == "http://ms-auth:8000"
    assert inst["environment"]["INTERNAL_SERVICE_TOKEN"]
    assert [s["source"] for s in inst["secrets"]] == ["jwt_public_key"]
    assert "http://localhost:8000/health" in " ".join(inst["healthcheck"]["test"])
    assert inst["depends_on"]["sql-init"]["condition"] == "service_completed_successfully"

    est = services["ms-estudiantes"]
    assert set(est["networks"].keys()) == {"backend_internal"}
    assert not est.get("ports")
    assert est["environment"]["SERVICE_NAME"] == "ms-estudiantes"
    assert est["environment"]["DB_NAME"] == "db_estudiantes"
    assert est["environment"]["DB_USER"] == "usr_estudiantes"
    assert est["environment"]["JWT_PUBLIC_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert est["environment"]["FERNET_KEY_PATH"] == "/run/secrets/fernet_key"
    assert est["environment"]["MINIO_ENDPOINT_URL"] == "http://minio:9000"
    assert est["environment"]["MS_INSTITUCIONES_URL"] == "http://ms-instituciones:8000"
    assert est["environment"]["MS_IDENTIDADES_URL"] == "http://ms-identidades:8000"
    assert est["environment"]["MS_CUIDADORES_URL"] == "http://ms-cuidadores:8000"
    assert est["environment"]["INTERNAL_SERVICE_TOKEN"] == services["ms-cuidadores"]["environment"]["INTERNAL_SERVICE_TOKEN"]
    assert [s["source"] for s in est["secrets"]] == ["jwt_public_key", "fernet_key"]
    assert "http://localhost:8000/health" in " ".join(est["healthcheck"]["test"])
    assert est["depends_on"]["sql-init"]["condition"] == "service_completed_successfully"
    assert est["depends_on"]["redis"]["condition"] == "service_healthy"
    assert est["depends_on"]["rabbitmq"]["condition"] == "service_healthy"
    assert est["depends_on"]["minio-init"]["condition"] == "service_completed_successfully"


def test_compose_registra_ms_auth_y_ms_identidades():
    services = _resolve_compose_config()["services"]

    ids = services["ms-identidades"]
    assert set(ids["networks"].keys()) == {"backend_internal"}
    assert ids["environment"]["DB_NAME"] == "db_identidades"
    assert ids["environment"]["DB_USER"] == "usr_identidades"
    assert [s["source"] for s in ids["secrets"]] == ["jwt_public_key", "fernet_key"]
    assert ids["environment"]["MS_AUTH_URL"] == "http://ms-auth:8000"
    assert ids["environment"]["FERNET_KEY_PATH"] == "/run/secrets/fernet_key"
    assert ids["environment"]["MINIO_ENDPOINT_URL"] == "http://minio:9000"
    # El alta de padre guarda la foto en el bucket que crea minio-init. El depends_on propio reemplaza
    # al de la base, así que debe repetir sus tres dependencias.
    esperadas = {
        "minio-init": "service_completed_successfully",
        "sql-init": "service_completed_successfully",
        "redis": "service_healthy",
        "rabbitmq": "service_healthy",
    }
    assert {nombre: dep["condition"] for nombre, dep in ids["depends_on"].items()} == esperadas

    auth = services["ms-auth"]
    assert set(auth["networks"].keys()) == {"backend_internal", "edge"}
    assert auth["environment"]["DB_NAME"] == "db_auth"
    assert auth["environment"]["DB_USER"] == "usr_auth"
    assert auth["environment"]["JWT_PRIVATE_KEY_PATH"] == "/run/secrets/jwt_private_key"
    assert auth["environment"]["FERNET_KEY_PATH"] == "/run/secrets/fernet_key"
    assert auth["environment"]["MS_IDENTIDADES_URL"] == "http://ms-identidades:8000"
    assert auth["environment"]["MS_INSTITUCIONES_URL"] == "http://ms-instituciones:8000"
    assert [s["source"] for s in auth["secrets"]] == ["jwt_public_key", "jwt_private_key", "fernet_key"]

    for svc in (ids, auth):
        assert not svc.get("ports")
        assert "http://localhost:8000/health" in " ".join(svc["healthcheck"]["test"])
    tokens = {services[n]["environment"]["INTERNAL_SERVICE_TOKEN"] for n in ("ms-auth", "ms-identidades", "ms-instituciones")}
    assert len(tokens) == 1

    # La llave que firma los tokens no puede llegar a ningún otro servicio.
    con_privada = [n for n, svc in services.items() if any(s["source"] == "jwt_private_key" for s in svc.get("secrets", []))]
    assert con_privada == ["ms-auth"]


def test_compose_registra_ms_cuidadores():
    services = _resolve_compose_config()["services"]

    cui = services["ms-cuidadores"]
    assert set(cui["networks"].keys()) == {"backend_internal"}
    assert not cui.get("ports")
    assert "http://localhost:8000/health" in " ".join(cui["healthcheck"]["test"])
    assert cui["environment"]["DB_NAME"] == "db_cuidadores"
    assert cui["environment"]["DB_USER"] == "usr_cuidadores"
    assert [s["source"] for s in cui["secrets"]] == ["jwt_public_key", "fernet_key", "hmac_autorizaciones_key"]
    assert cui["environment"]["FERNET_KEY_PATH"] == "/run/secrets/fernet_key"
    assert cui["environment"]["HMAC_AUTORIZACIONES_KEY_PATH"] == "/run/secrets/hmac_autorizaciones_key"
    assert cui["environment"]["MS_ESTUDIANTES_URL"] == "http://ms-estudiantes:8000"
    assert cui["environment"]["INTERNAL_SERVICE_TOKEN"] == services["ms-auth"]["environment"]["INTERNAL_SERVICE_TOKEN"]

    # Las fotos van al mismo MinIO y bucket que las de ms-identidades, y ese bucket lo crea minio-init.
    ids = services["ms-identidades"]["environment"]
    for variable in (
        "MINIO_ENDPOINT_URL", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "MINIO_BUCKET_DOCUMENTOS", "MINIO_REGION",
    ):
        assert cui["environment"][variable] == ids[variable], variable
    assert {nombre: dep["condition"] for nombre, dep in cui["depends_on"].items()} == {
        "sql-init": "service_completed_successfully",
        "redis": "service_healthy",
        "rabbitmq": "service_healthy",
        "minio-init": "service_completed_successfully",
    }

    for nombre in ("ms-identidades", "ms-cuidadores"):
        for variable in ("DB_ENCRYPT", "DB_TRUST_SERVER_CERTIFICATE"):
            assert variable in services[nombre]["environment"], f"{nombre} no recibe {variable}"


def test_compose_registra_ms_retiros_con_su_propia_llave_hmac():
    services = _resolve_compose_config()["services"]

    ret = services["ms-retiros"]
    assert set(ret["networks"].keys()) == {"backend_internal"}
    assert not ret.get("ports")
    assert "http://localhost:8000/health" in " ".join(ret["healthcheck"]["test"])
    assert ret["environment"]["DB_NAME"] == "db_retiros"
    assert ret["environment"]["DB_USER"] == "usr_retiros"
    assert ret["environment"]["HMAC_PASES_KEY_PATH"] == "/run/secrets/hmac_pases_key"
    assert ret["environment"]["FERNET_KEY_PATH"] == "/run/secrets/fernet_key"
    assert ret["environment"]["MINIO_BUCKET_EVIDENCIAS"] == "evidencias-retiro"
    assert [s["source"] for s in ret["secrets"]] == ["jwt_public_key", "hmac_pases_key", "fernet_key"]
    for nombre in ("ms-cuidadores", "ms-estudiantes", "ms-instituciones", "ms-identidades"):
        assert ret["environment"][f"{nombre.upper().replace('-', '_')}_URL"] == f"http://{nombre}:8000"
    assert ret["environment"]["INTERNAL_SERVICE_TOKEN"] == services["ms-cuidadores"]["environment"]["INTERNAL_SERVICE_TOKEN"]
    assert {nombre: dep["condition"] for nombre, dep in ret["depends_on"].items()} == {
        "sql-init": "service_completed_successfully",
        "redis": "service_healthy",
        "rabbitmq": "service_healthy",
        "minio-init": "service_completed_successfully",
    }

    # Quien firma pases no firma autorizaciones, y al revés (decisión d).
    def con(secreto):
        return [n for n, svc in services.items() if any(s["source"] == secreto for s in svc.get("secrets", []))]

    # El worker también: al anular un pase lo vuelve a firmar (#33). La purga lo monta solo para arrancar.
    # `docker compose config` emite los servicios en orden alfabético.
    assert con("hmac_pases_key") == ["ms-retiros", "ms-retiros-retencion", "ms-retiros-worker"]
    # El worker de retención es parte de ms-cuidadores: comprueba y actualiza la firma de lo que vence.
    assert con("hmac_autorizaciones_key") == ["ms-cuidadores", "ms-cuidadores-retencion"]


def test_compose_registra_el_publicador_de_ms_retiros():
    services = _resolve_compose_config()["services"]
    worker, api = services["ms-retiros-avisos"], services["ms-retiros"]
    assert worker["command"] == ["python", "manage.py", "enviar_avisos"]
    assert worker["restart"] == "unless-stopped"
    assert set(worker["networks"].keys()) == {"backend_internal"} and not worker.get("ports")
    # Espera a ms-retiros: sus migraciones crean la tabla de avisos.
    assert worker["depends_on"]["ms-retiros"]["condition"] == "service_healthy"
    assert {"sql-init", "rabbitmq"} <= set(worker["depends_on"])
    assert "redis" not in worker["depends_on"]
    for variable in ("RABBITMQ_URL", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        assert worker["environment"][variable] == api["environment"][variable]
    # No firma, no descifra y no llama a otros servicios.
    assert "INTERNAL_SERVICE_TOKEN" not in worker["environment"]
    assert [s["source"] for s in worker["secrets"]] == ["jwt_public_key"]
    assert worker["environment"]["HMAC_PASES_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert worker["environment"]["FERNET_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert worker["environment"]["PYTHONUNBUFFERED"] == "1"
    assert worker["environment"]["AVISOS_ESPERA_SEGUNDOS"] == "5"
    assert worker["environment"]["AVISOS_LOTE"] == "100"
    assert worker["environment"]["AVISOS_ARRENDAMIENTO_SEGUNDOS"] == "60"
    assert worker["environment"]["AVISOS_MAX_INTENTOS_CUERPO"] == "5"
    assert api["environment"]["AVISOS_LOTE"] == "100"
    assert api["environment"]["AVISOS_HILOS_MAX"] == "4"
    tls = ("DB_ENCRYPT", "DB_TRUST_SERVER_CERTIFICATE", "DB_SERVER_CERTIFICATE")
    for variable in tls:
        assert worker["environment"][variable] == services["ms-auth-worker"]["environment"][variable]


def test_compose_registra_el_worker_de_revocaciones_de_ms_retiros():
    services = _resolve_compose_config()["services"]
    worker, ret = services["ms-retiros-worker"], services["ms-retiros"]
    assert worker["command"] == ["python", "manage.py", "consumir_revocaciones"]
    assert worker["restart"] == "unless-stopped"
    assert set(worker["networks"].keys()) == {"backend_internal"} and not worker.get("ports")
    # Espera a ms-retiros: sus migraciones crean las columnas del emisor.
    assert worker["depends_on"]["ms-retiros"]["condition"] == "service_healthy"
    assert {"sql-init", "redis", "rabbitmq"} <= set(worker["depends_on"])
    # Anula en la misma base, deja la marca en el mismo Redis y firma con la misma llave.
    for variable in ("REDIS_URL", "RABBITMQ_URL", "DB_NAME", "DB_USER", "DB_PASSWORD", "HMAC_PASES_KEY_PATH"):
        assert worker["environment"][variable] == ret["environment"][variable]
    # No llama a otros servicios ni descifra la evidencia.
    assert "INTERNAL_SERVICE_TOKEN" not in worker["environment"]
    assert worker["environment"]["FERNET_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert "fernet_key" not in [s["source"] for s in worker["secrets"]]


def test_compose_registra_el_worker_de_ms_auth_sin_sus_secretos():
    services = _resolve_compose_config()["services"]
    worker, auth = services["ms-auth-worker"], services["ms-auth"]
    assert worker["command"] == ["python", "manage.py", "consumir_revocaciones"]
    assert worker["restart"] == "unless-stopped"
    assert set(worker["networks"].keys()) == {"backend_internal"} and not worker.get("ports")
    assert set(worker["depends_on"]) == {"sql-init", "redis", "rabbitmq"}
    # Cierra sesiones en el mismo Redis y bloquea filas en la misma base que ms-auth.
    for variable in ("REDIS_URL", "RABBITMQ_URL", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        assert worker["environment"][variable] == auth["environment"][variable]
    # No firma ni descifra: no recibe la llave privada, la Fernet ni el token interno.
    assert [s["source"] for s in worker["secrets"]] == ["jwt_public_key"]
    for variable in ("JWT_PRIVATE_KEY_PATH", "FERNET_KEY_PATH"):
        assert worker["environment"][variable] == "/run/secrets/jwt_public_key"
    assert worker["environment"]["INTERNAL_SERVICE_TOKEN"] != auth["environment"]["INTERNAL_SERVICE_TOKEN"]


def test_compose_registra_el_reintento_de_avisos_de_ms_auth():
    services = _resolve_compose_config()["services"]
    worker, auth = services["ms-auth-avisos"], services["ms-auth"]
    assert worker["command"] == ["python", "manage.py", "enviar_avisos"]
    assert worker["restart"] == "unless-stopped"
    assert set(worker["networks"].keys()) == {"backend_internal"} and not worker.get("ports")
    # Espera a ms-auth: sus migraciones crean la tabla de avisos.
    assert worker["depends_on"]["ms-auth"]["condition"] == "service_healthy"
    assert {"sql-init", "rabbitmq"} <= set(worker["depends_on"])
    for variable in ("RABBITMQ_URL", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        assert worker["environment"][variable] == auth["environment"][variable]
    # No firma ni descifra: no recibe la llave privada, la Fernet ni el token interno.
    assert [s["source"] for s in worker["secrets"]] == ["jwt_public_key"]
    for variable in ("JWT_PRIVATE_KEY_PATH", "FERNET_KEY_PATH"):
        assert worker["environment"][variable] == "/run/secrets/jwt_public_key"
    assert worker["environment"]["INTERNAL_SERVICE_TOKEN"] != auth["environment"]["INTERNAL_SERVICE_TOKEN"]
    assert len(worker["environment"]["INTERNAL_SERVICE_TOKEN"]) >= 32
    assert worker["environment"]["PYTHONUNBUFFERED"] == "1"


def test_compose_registra_el_worker_de_avisos_de_ms_identidades():
    services = _resolve_compose_config()["services"]
    worker, ids = services["ms-identidades-worker"], services["ms-identidades"]
    assert worker["command"] == ["python", "manage.py", "enviar_avisos"]
    assert worker["restart"] == "unless-stopped"
    assert set(worker["networks"].keys()) == {"backend_internal"} and not worker.get("ports")
    # Espera a ms-identidades: sus migraciones crean la tabla de avisos.
    assert worker["depends_on"]["ms-identidades"]["condition"] == "service_healthy"
    assert {"sql-init", "rabbitmq"} <= set(worker["depends_on"])
    # Lee los avisos de la misma base y los publica en el mismo RabbitMQ.
    for variable in ("RABBITMQ_URL", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        assert worker["environment"][variable] == ids["environment"][variable]
    # No atiende HTTP: no recibe el token interno.
    assert "INTERNAL_SERVICE_TOKEN" not in worker["environment"]
    assert [s["source"] for s in worker["secrets"]] == ["jwt_public_key"]
    # Con TLS estricto por defecto (PR #92), sin estas variables no conectaría al SQL Server local.
    tls = ("DB_ENCRYPT", "DB_TRUST_SERVER_CERTIFICATE", "DB_SERVER_CERTIFICATE")
    for variable in tls:
        assert worker["environment"][variable] == services["ms-auth-worker"]["environment"][variable]
    assert worker["environment"]["PYTHONUNBUFFERED"] == "1"


def test_compose_auditoria_separa_migrador_y_usuario_minimos_privilegios():
    services = _resolve_compose_config()["services"]
    assert "DB_AUDITORIA_MIGRATOR_PASSWORD" in services["sql-init"]["environment"]

    migrator = services["ms-auditoria-migrate"]
    api = services["ms-auditoria"]
    worker = services["ms-auditoria-worker"]

    assert migrator["restart"] == "no"
    assert migrator["command"] == ["python", "manage.py", "migrate", "--noinput"]
    assert migrator["environment"]["DB_NAME"] == "db_auditoria"
    assert migrator["environment"]["DB_USER"] == "usr_auditoria_migrator"
    assert migrator["environment"]["DB_PASSWORD"] != api["environment"]["DB_PASSWORD"]
    assert set(migrator["networks"].keys()) == {"backend_internal"} and not migrator.get("ports")

    assert "migrate" not in " ".join(api["command"])
    for svc in (api, worker):
        assert svc["environment"]["DB_NAME"] == "db_auditoria"
        assert svc["environment"]["DB_USER"] == "usr_auditoria"
        assert svc["depends_on"]["ms-auditoria-migrate"]["condition"] == "service_completed_successfully"
        assert svc["depends_on"]["sql-init"]["condition"] == "service_completed_successfully"


def test_compose_programa_la_retencion_de_fotos_de_ms_cuidadores():
    services = _resolve_compose_config()["services"]
    cron, api = services["ms-cuidadores-retencion"], services["ms-cuidadores"]

    orden = " ".join(cron["command"])
    assert "python manage.py aplicar_retencion ||" in orden and "while true" in orden
    assert "sleep $${RETENCION_INTERVALO_SEGUNDOS}" in orden
    assert cron["environment"]["RETENCION_INTERVALO_SEGUNDOS"] == "3600"
    # La misma base, el mismo MinIO y la misma llave HMAC que la API: borra y vence lo que ella guardó.
    propias = {"RETENCION_INTERVALO_SEGUNDOS", "FERNET_KEY_PATH", "INTERNAL_SERVICE_TOKEN"}
    entorno = {k: v for k, v in cron["environment"].items() if k not in propias}
    assert entorno == {k: v for k, v in api["environment"].items() if k not in propias}
    assert cron["environment"]["HMAC_AUTORIZACIONES_KEY_PATH"] == api["environment"]["HMAC_AUTORIZACIONES_KEY_PATH"]
    # Sin la llave Fernet ni el token interno: no descifra fotos ni llama a otros servicios.
    assert [s["source"] for s in cron["secrets"]] == ["jwt_public_key", "hmac_autorizaciones_key"]
    assert cron["environment"]["FERNET_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert cron["environment"]["INTERNAL_SERVICE_TOKEN"] == ""
    assert cron["build"] == api["build"]
    assert cron["restart"] == "unless-stopped"
    assert set(cron["networks"]) == {"backend_internal"} and not cron.get("ports")
    assert {nombre: dep["condition"] for nombre, dep in cron["depends_on"].items()} == {
        "ms-cuidadores": "service_healthy",
        "minio-init": "service_completed_successfully",
    }


def test_compose_programa_la_purga_de_evidencia_de_ms_retiros():
    services = _resolve_compose_config()["services"]
    cron, api = services["ms-retiros-retencion"], services["ms-retiros"]

    orden = " ".join(cron["command"])
    assert "python manage.py purgar_evidencias ||" in orden and "while true" in orden
    assert "sleep $${RETENCION_EVIDENCIA_INTERVALO_SEGUNDOS}" in orden
    assert cron["environment"]["RETENCION_EVIDENCIA_INTERVALO_SEGUNDOS"] == "3600"
    assert cron["environment"]["MS_INSTITUCIONES_URL"] == "http://ms-instituciones:8000"
    assert cron["environment"]["MINIO_BUCKET_EVIDENCIAS"] == api["environment"]["MINIO_BUCKET_EVIDENCIAS"]
    assert cron["environment"]["DB_NAME"] == api["environment"]["DB_NAME"]
    assert cron["environment"]["HMAC_PASES_KEY_PATH"] == api["environment"]["HMAC_PASES_KEY_PATH"]
    # Lee el plazo con el token interno y borra objetos. No recibe la llave Fernet: no descifra.
    assert [s["source"] for s in cron["secrets"]] == ["jwt_public_key", "hmac_pases_key"]
    assert cron["environment"]["FERNET_KEY_PATH"] == "/run/secrets/jwt_public_key"
    assert cron["environment"]["INTERNAL_SERVICE_TOKEN"] == api["environment"]["INTERNAL_SERVICE_TOKEN"]
    assert cron["build"] == api["build"]
    assert cron["restart"] == "unless-stopped"
    assert cron.get("init") is True
    assert set(cron["networks"]) == {"backend_internal"} and not cron.get("ports")
    assert {nombre: dep["condition"] for nombre, dep in cron["depends_on"].items()} == {
        "ms-retiros": "service_healthy",
        "minio-init": "service_completed_successfully",
    }


def test_compose_registra_ms_chat_sobre_daphne():
    services = _resolve_compose_config()["services"]
    chat = services["ms-chat"]

    orden = " ".join(chat["command"])
    assert "manage.py migrate --noinput" in orden
    assert "exec daphne -b 0.0.0.0 -p 8000 config.asgi:application" in orden
    assert set(chat["networks"]) == {"backend_internal"} and not chat.get("ports")
    assert "http://localhost:8000/health" in " ".join(chat["healthcheck"]["test"])
    assert (chat["environment"]["DB_NAME"], chat["environment"]["DB_USER"]) == ("db_chat", "usr_chat")
    assert chat["environment"]["MS_IDENTIDADES_URL"] == "http://ms-identidades:8000"
    token = services["ms-identidades"]["environment"]["INTERNAL_SERVICE_TOKEN"]
    assert chat["environment"]["INTERNAL_SERVICE_TOKEN"] == token
    # Solo valida tokens: no firma ni cifra.
    assert [s["source"] for s in chat["secrets"]] == ["jwt_public_key"]


def test_compose_programa_la_purga_de_mensajes_de_ms_chat():
    services = _resolve_compose_config()["services"]
    cron, api = services["ms-chat-retencion"], services["ms-chat"]

    orden = " ".join(cron["command"])
    assert "python manage.py purgar_mensajes ||" in orden and "while true" in orden
    assert "sleep $${RETENCION_CHAT_INTERVALO_SEGUNDOS}" in orden
    assert cron["environment"]["RETENCION_CHAT_INTERVALO_SEGUNDOS"] == "3600"
    for variable in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        assert cron["environment"][variable] == api["environment"][variable], variable
    # No llama a otros servicios.
    assert "INTERNAL_SERVICE_TOKEN" not in cron["environment"]
    assert [s["source"] for s in cron["secrets"]] == ["jwt_public_key"]
    assert cron["build"] == api["build"]
    assert cron["restart"] == "unless-stopped"
    assert cron.get("init") is True
    assert set(cron["networks"]) == {"backend_internal"} and not cron.get("ports")
    assert {n: dep["condition"] for n, dep in cron["depends_on"].items()} == {"ms-chat": "service_healthy"}


def test_sqlserver_tls_usa_certificado_de_ca_y_contenedores_confian_en_la_ca():
    mssql_conf_path = SQL_INIT_DIR / "mssql.conf"
    start_script_path = SQL_INIT_DIR / "start-sqlserver.sh"
    entrypoint_path = REPO_ROOT / "shared" / "docker-entrypoint.sh"

    mssql_conf = mssql_conf_path.read_text(encoding="utf-8")
    assert "\r\n" not in mssql_conf
    assert "[network]" in mssql_conf
    assert "tlscert = /tmp/sqlserver-tls/sqlserver.pem" in mssql_conf
    assert "tlskey = /tmp/sqlserver-tls/sqlserver.key" in mssql_conf
    assert "forceencryption = 1" in mssql_conf

    for script_path in (start_script_path, entrypoint_path):
        assert "\r\n" not in script_path.read_text(encoding="utf-8")
        syntax = subprocess.run(["/bin/sh", "-n", str(script_path)], capture_output=True, text=True, check=False)
        assert syntax.returncode == 0, syntax.stderr

    parsed = _resolve_compose_config()
    services = parsed["services"]

    sqlserver = services["sqlserver"]
    assert sqlserver["entrypoint"] == ["/bin/sh", "/sql-init/start-sqlserver.sh"]
    assert [s["source"] for s in sqlserver["secrets"]] == ["sqlserver_tls_cert", "sqlserver_tls_key"]
    assert any(
        isinstance(vol, dict) and vol.get("target") == "/var/opt/mssql/mssql.conf" and vol.get("read_only") is True
        for vol in sqlserver["volumes"]
    )
    assert any(
        isinstance(vol, dict) and vol.get("target") == "/sql-init/start-sqlserver.sh" and vol.get("read_only") is True
        for vol in sqlserver["volumes"]
    )

    django_services = [
        nombre
        for nombre in services
        if nombre.startswith("ms-")
    ]
    assert "ms-auditoria-migrate" in django_services
    assert "ms-auditoria-worker" in django_services
    assert "ms-notificaciones-worker" in django_services
    assert "ms-alertas-worker" in django_services
    assert "ms-auth-worker" in django_services
    assert "ms-auth-avisos" in django_services
    assert "ms-identidades-worker" in django_services
    assert "ms-retiros-avisos" in django_services

    for nombre in django_services:
        svc = services[nombre]
        env = svc["environment"]
        assert env["DB_ENCRYPT"] == "true", f"{nombre} debe activar DB_ENCRYPT=true"
        assert env["DB_TRUST_SERVER_CERTIFICATE"] == "false", (
            f"{nombre} debe validar el certificado de SQL Server (DB_TRUST_SERVER_CERTIFICATE=false)"
        )
        assert env["DB_SERVER_CERTIFICATE"] == "", f"{nombre} debe dejar DB_SERVER_CERTIFICATE vacía"
        assert any(
            isinstance(vol, dict)
            and vol.get("target") == "/usr/local/share/ca-certificates/retiro-sqlserver-ca.crt"
            and vol.get("read_only") is True
            for vol in svc.get("volumes", [])
        ), f"{nombre} debe montar la CA de SQL Server en /usr/local/share/ca-certificates/"

    for dockerfile in sorted((REPO_ROOT / "services").glob("*/Dockerfile")):
        content = dockerfile.read_text(encoding="utf-8")
        assert "ca-certificates" in content, f"{dockerfile.relative_to(REPO_ROOT)} debe instalar ca-certificates"
        assert 'ENTRYPOINT ["/app/shared/docker-entrypoint.sh"]' in content, (
            f"{dockerfile.relative_to(REPO_ROOT)} debe usar shared/docker-entrypoint.sh"
        )

    for settings_py in sorted((REPO_ROOT / "services").glob("*/config/settings.py")):
        content = settings_py.read_text(encoding="utf-8")
        assert "TrustServerCertificate=yes" not in content, (
            f"{settings_py.relative_to(REPO_ROOT)} no debe fijar TrustServerCertificate=yes"
        )


def test_compose_registra_el_worker_de_avisos_de_ms_cuidadores():
    services = _resolve_compose_config()["services"]
    worker, api = services["ms-cuidadores-worker"], services["ms-cuidadores"]

    assert worker["command"] == ["python", "manage.py", "enviar_avisos"]
    assert worker["build"] == api["build"]
    assert worker["restart"] == "unless-stopped"
    assert set(worker["networks"]) == {"backend_internal"} and not worker.get("ports")
    assert {nombre: dep["condition"] for nombre, dep in worker["depends_on"].items()} == {
        "sql-init": "service_completed_successfully",
        "rabbitmq": "service_healthy",
        # Sus migraciones crean la tabla de avisos.
        "ms-cuidadores": "service_healthy",
    }
    # La misma base y el mismo RabbitMQ que la API, con TLS validado contra la misma CA.
    for variable in (
        "RABBITMQ_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD",
        "DB_ENCRYPT", "DB_TRUST_SERVER_CERTIFICATE", "DB_SERVER_CERTIFICATE",
    ):
        assert worker["environment"][variable] == api["environment"][variable], variable
    assert worker["volumes"] == api["volumes"]
    assert worker["environment"]["PYTHONUNBUFFERED"] == "1"
    # No firma, no cifra ni llama a nadie: solo la llave pública, y las rutas exigidas van a un archivo inútil.
    assert [s["source"] for s in worker["secrets"]] == ["jwt_public_key"]
    for variable in ("FERNET_KEY_PATH", "HMAC_AUTORIZACIONES_KEY_PATH"):
        assert worker["environment"][variable] == "/run/secrets/jwt_public_key"
    for variable in ("INTERNAL_SERVICE_TOKEN", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "MS_IDENTIDADES_URL"):
        assert variable not in worker["environment"], variable
