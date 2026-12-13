"""Invariantes del contrato de auth. No levanta Django ni base de datos."""

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
OPENAPI = RAIZ / "contracts" / "auth.openapi.json"
JWT = RAIZ / "contracts" / "jwt.md"
GITIGNORE = RAIZ / ".gitignore"
README_WS = RAIZ / "services" / "ms-notificaciones" / "README.md"

CLAIMS = [
    "sub",
    "perfil_id",
    "rol",
    "institucion_id",
    "token_type",
    "jti",
    "iat",
    "exp",
    "step_up",
]
ROLES = ["ADMIN_SISTEMA", "ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"]
RUTAS = {
    "/api/v1/auth/ingresar/",
    "/api/v1/auth/refresh/",
    "/api/v1/auth/cerrar-sesion/",
    "/api/v1/auth/reautenticar/",
    "/api/v1/auth/cambiar-contrasena-temporal/",
    "/api/v1/auth/solicitar-recuperacion/",
    "/api/v1/auth/confirmar-recuperacion/",
}


def contrato():
    return json.loads(OPENAPI.read_text(encoding="utf-8"))


def esquema(doc, nombre):
    return doc["components"]["schemas"][nombre]


def test_openapi_cubre_las_rutas_de_auth():
    doc = contrato()
    assert doc["openapi"].startswith("3.0.")
    assert set(doc["paths"]) == RUTAS
    assert all(doc["paths"][ruta]["post"]["security"] == [] or "bearerAccess" in json.dumps(doc["paths"][ruta]["post"].get("security")) for ruta in RUTAS)


def test_claims_roles_y_ttl_coinciden_con_jwt_md():
    doc = contrato()
    duracion = doc["x-retiro-duraciones"]
    access = esquema(doc, "ClaimsAccess")
    refresh = esquema(doc, "ClaimsRefresh")
    texto = JWT.read_text(encoding="utf-8")

    assert duracion["access_segundos"] == 900
    assert duracion["refresh_segundos"] == 604800
    assert duracion["step_up_segundos"] == 300
    assert duracion["bloqueo_intentos"] == 3
    assert duracion["bloqueo_segundos"] == 900
    assert duracion["recuperacion_segundos"] == 900
    assert duracion["clave_temporal_horas"] == 72
    assert duracion["wss_auth_segundos"] == 5
    assert doc["x-retiro-roles"] == ROLES
    assert doc["x-retiro-claims"] == CLAIMS
    assert access["additionalProperties"] is False
    assert refresh["additionalProperties"] is False
    assert access["required"] == CLAIMS
    assert list(access["properties"]) == CLAIMS
    assert access["properties"]["rol"]["enum"] == ROLES
    assert access["properties"]["sub"]["type"] == "string"
    assert access["properties"]["institucion_id"]["nullable"] is True
    assert access["properties"]["token_type"]["enum"] == ["access"]
    assert refresh["required"] == CLAIMS
    assert refresh["properties"]["token_type"]["enum"] == ["refresh"]
    assert refresh["properties"]["step_up"]["enum"] == [False]
    assert refresh["properties"]["rol"]["enum"] == ROLES

    for claim in CLAIMS:
        assert f'"{claim}"' in texto
    for rol in ROLES:
        assert rol in texto
    assert "15 minutos" in texto
    assert "7 días" in texto
    assert "900" in texto
    assert "604800" in texto
    assert "300" in texto
    assert "1733600900" in texto
    assert "1733600300" in texto


def test_reautenticar_no_renueva_el_refresh():
    doc = contrato()
    step = esquema(doc, "DatosStepUp")
    renovado = esquema(doc, "DatosAccess")
    sesion = esquema(doc, "DatosTokens")

    assert "refresh" not in step["properties"]
    assert "refresh" not in renovado["properties"]
    assert step["properties"]["expira_en"]["enum"] == [300]
    assert step["properties"]["step_up"]["enum"] == [True]
    assert renovado["properties"]["expira_en"]["enum"] == [900]
    assert renovado["properties"]["step_up"]["enum"] == [False]
    assert sesion["properties"]["expira_en"]["enum"] == [900]
    assert "refresh" in sesion["required"]
    assert doc["paths"]["/api/v1/auth/reautenticar/"]["post"]["security"] == [{"bearerAccess": []}]
    assert doc["paths"]["/api/v1/auth/refresh/"]["post"]["security"] == []
    assert "refresh_token" not in json.dumps(doc["paths"]["/api/v1/auth/refresh/"])


def test_ingresar_no_entrega_jwt_ni_secreto_en_los_bordes():
    doc = contrato()
    ingresar = doc["paths"]["/api/v1/auth/ingresar/"]["post"]
    cambio = doc["paths"]["/api/v1/auth/cambiar-contrasena-temporal/"]["post"]
    pedir = doc["paths"]["/api/v1/auth/solicitar-recuperacion/"]["post"]
    confirmar = doc["paths"]["/api/v1/auth/confirmar-recuperacion/"]["post"]
    resultado = esquema(doc, "ResultadoIngreso")
    error = esquema(doc, "Error")
    fallo = doc["components"]["responses"]["AutenticacionFallida"]

    assert [item["$ref"] for item in resultado["oneOf"]] == [
        "#/components/schemas/DatosTokens",
        "#/components/schemas/DatosCambioObligatorio",
    ]
    assert "secreto_totp" not in json.dumps(resultado)
    assert "secreto_totp" not in json.dumps(esquema(doc, "DatosCambioObligatorio"))
    assert "access" not in esquema(doc, "DatosCambioObligatorio")["properties"]
    assert "secreto_totp" in esquema(doc, "DatosEnrolado")["required"]
    assert "access" not in esquema(doc, "DatosEnrolado")["properties"]
    assert cambio["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/RespuestaEnrolamiento")
    assert pedir["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/RespuestaVacia")
    assert "token" not in esquema(doc, "DatosVacios").get("properties", {})
    assert confirmar["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/RespuestaVacia")
    assert "403" not in ingresar["responses"]
    assert "423" not in ingresar["responses"]
    assert fallo["content"]["application/json"]["example"]["error"]["codigo"] == "AUTENTICACION_FALLIDA"
    assert "PENDIENTE" in fallo["description"]
    assert "PENDIENTE" in ingresar["description"]
    assert set(error["properties"]["error"]["properties"]["codigo"]["enum"]) >= {
        "AUTENTICACION_FALLIDA",
        "POLITICA_CONTRASENA",
        "TOKEN_INVALIDO",
    }
    assert esquema(doc, "ContrasenaNueva")["minLength"] == 10
    assert esquema(doc, "ContrasenaNueva")["maxLength"] == 64
    assert esquema(doc, "Ingreso")["properties"]["codigo_totp"]["pattern"] == "^[0-9]{6}$"


def test_el_token_no_viaja_en_la_url_ni_hay_llaves_en_el_contrato():
    doc = contrato()
    wss = doc["x-retiro-wss"]
    texto = json.dumps(doc)
    jwt = JWT.read_text(encoding="utf-8")
    readme = " ".join(README_WS.read_text(encoding="utf-8").split())
    gitignore = GITIGNORE.read_text(encoding="utf-8")

    assert wss["token_en_la_url"] is False
    assert wss["cierre_si_falla"] == 4001
    assert wss["espera_segundos"] == 5
    assert wss["primer_mensaje"] == {"evento": "auth", "token": "<access>"}
    assert wss["respuesta"] == {"evento": "auth.ok"}
    assert "?token=" not in texto
    assert "BEGIN PRIVATE" not in texto
    assert "BEGIN PUBLIC" not in texto
    for ruta, path in doc["paths"].items():
        assert "token=" not in ruta
        for parametro in path["post"].get("parameters", []):
            assert not (parametro.get("in") == "query" and parametro.get("name") == "token")

    assert "4001" in jwt
    assert "auth.ok" in jwt
    assert "no va en la URL" in jwt
    assert "JWT_PRIVATE_KEY_PATH" in jwt
    assert "JWT_PUBLIC_KEY_PATH" in jwt
    assert "no es un tercer token" in jwt
    assert "PENDIENTE" in jwt
    assert '{"evento": "auth", "token": "<access>"}' in jwt
    assert "Ninguna llave se commitea." in jwt
    assert "jwt_public.pem" not in jwt
    assert "vive en el repo" not in jwt
    assert "BEGIN PRIVATE" not in jwt

    assert "No va en la URL" in readme
    assert "4001" in readme
    assert "no es el contrato" in readme

    assert ".env" in gitignore
    assert "!.env.example" in gitignore
    assert "shared/keys/" in gitignore
    assert "*.pem" in gitignore
    assert "WS /ws/notificaciones/?token=" not in readme
