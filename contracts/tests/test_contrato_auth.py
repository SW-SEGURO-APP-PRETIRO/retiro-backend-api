"""Invariantes del contrato de auth. No levanta Django ni base de datos."""

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from shared.jwt_plazos import (  # noqa: E402
    ESPERA_WSS_SEGUNDOS,
    ROLES_CERRADOS,
    VIDA_ACCESS_SEGUNDOS,
    VIDA_STEP_UP_SEGUNDOS,
)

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
ROLES = [
    "ADMIN_SISTEMA",
    "ADMIN_ESCOLAR",
    "PADRE",
    "GUARDIA",
    "CUIDADOR_FIJO",
]
RUTAS = [
    "/api/v1/auth/ingresar/",
    "/api/v1/auth/refresh/",
    "/api/v1/auth/cerrar-sesion/",
    "/api/v1/auth/reautenticar/",
    "/api/v1/auth/cambiar-contrasena-temporal/",
    "/api/v1/auth/enrolar-totp/",
    "/api/v1/auth/confirmar-enrolamiento/",
    "/api/v1/auth/solicitar-recuperacion/",
    "/api/v1/auth/confirmar-recuperacion/",
]
CUENTAS = "/api/v1/auth/cuentas/"
# Rutas de ADMIN_SISTEMA (BE-1.10) y el método de cada una.
RUTAS_CUENTAS = {
    CUENTAS: "get",
    f"{CUENTAS}{{usuario_id}}/bloquear/": "post",
    f"{CUENTAS}{{usuario_id}}/desbloquear/": "post",
    f"{CUENTAS}{{usuario_id}}/sustituir/": "post",
}


def contrato():
    return json.loads(OPENAPI.read_text(encoding="utf-8"))


def esquema(doc, nombre):
    return doc["components"]["schemas"][nombre]


def _parametros(nodo):
    if isinstance(nodo, dict):
        if "name" in nodo and "in" in nodo:
            yield nodo
        for valor in nodo.values():
            yield from _parametros(valor)
    elif isinstance(nodo, list):
        for valor in nodo:
            yield from _parametros(valor)


def test_duraciones_claims_y_roles():
    doc = contrato()
    assert doc["openapi"].startswith("3.0.")
    duraciones = doc["x-retiro-duraciones"]
    assert duraciones["access_segundos"] == 900
    assert duraciones["refresh_segundos"] == 604800
    assert duraciones["step_up_segundos"] == 300
    assert duraciones["bloqueo_intentos"] == 3
    assert duraciones["bloqueo_segundos"] == 900
    assert duraciones["recuperacion_segundos"] == 900
    assert duraciones["ticket_segundos"] == 900
    assert duraciones["clave_temporal_horas"] == 72
    assert duraciones["wss_auth_segundos"] == 5
    assert VIDA_ACCESS_SEGUNDOS == duraciones["access_segundos"]
    assert VIDA_STEP_UP_SEGUNDOS == duraciones["step_up_segundos"]
    assert ESPERA_WSS_SEGUNDOS == duraciones["wss_auth_segundos"]
    assert ROLES_CERRADOS == frozenset(ROLES)
    auth = (RAIZ / "shared" / "jwt_auth.py").read_text(encoding="utf-8")
    consumers = (
        RAIZ / "services" / "ms-notificaciones" / "core" / "consumers.py"
    ).read_text(encoding="utf-8")
    assert "from shared.jwt_plazos import" in auth
    assert "VIDA_ACCESS_SEGUNDOS = 900" not in auth
    assert "from shared.jwt_plazos import ESPERA_WSS_SEGUNDOS" in consumers
    assert "ESPERA_AUTH_S = ESPERA_WSS_SEGUNDOS" in consumers
    assert doc["x-retiro-claims"] == CLAIMS
    assert doc["x-retiro-roles"] == ROLES


def test_claims_del_access_y_del_refresh():
    doc = contrato()
    access = esquema(doc, "ClaimsAccess")
    refresh = esquema(doc, "ClaimsRefresh")
    assert access["required"] == CLAIMS
    assert refresh["required"] == CLAIMS
    assert access["additionalProperties"] is False
    assert refresh["additionalProperties"] is False
    assert access["properties"]["rol"]["enum"] == ROLES
    assert refresh["properties"]["rol"]["enum"] == ROLES
    assert access["properties"]["institucion_id"]["nullable"] is True
    assert access["properties"]["step_up"]["type"] == "boolean"
    assert access["properties"]["token_type"]["enum"] == ["access"]
    assert refresh["properties"]["token_type"]["enum"] == ["refresh"]
    assert refresh["properties"]["step_up"]["enum"] == [False]


def test_rutas_y_quien_lleva_bearer():
    doc = contrato()
    assert list(doc["paths"]) == RUTAS + list(RUTAS_CUENTAS)
    for ruta, metodo in RUTAS_CUENTAS.items():
        assert list(doc["paths"][ruta]) == [metodo]
        assert doc["paths"][ruta][metodo]["security"] == [{"bearerAccess": []}]
        assert {"401", "403"} <= set(doc["paths"][ruta][metodo]["responses"])
    for ruta in RUTAS:
        assert list(doc["paths"][ruta]) == ["post"]
        assert "/api/v1/autenticacion/" not in ruta

    publicas = {
        "/api/v1/auth/ingresar/",
        "/api/v1/auth/refresh/",
        "/api/v1/auth/cambiar-contrasena-temporal/",
        "/api/v1/auth/enrolar-totp/",
        "/api/v1/auth/confirmar-enrolamiento/",
        "/api/v1/auth/solicitar-recuperacion/",
        "/api/v1/auth/confirmar-recuperacion/",
    }
    for ruta in publicas:
        assert doc["paths"][ruta]["post"]["security"] == []

    for ruta in ("/api/v1/auth/cerrar-sesion/", "/api/v1/auth/reautenticar/"):
        assert doc["paths"][ruta]["post"]["security"] == [{"bearerAccess": []}]

    def respuesta(ruta, codigo):
        return doc["paths"][ruta]["post"]["responses"][codigo]["$ref"]

    assert respuesta("/api/v1/auth/ingresar/", "401").endswith("/AutenticacionFallida")
    assert respuesta("/api/v1/auth/refresh/", "401").endswith("/TokenInvalido")
    assert respuesta("/api/v1/auth/cerrar-sesion/", "401").endswith("/TokenInvalido")
    assert respuesta("/api/v1/auth/reautenticar/", "401").endswith("/ReautenticacionFallida")
    reaut = doc["components"]["responses"]["ReautenticacionFallida"]["content"][
        "application/json"
    ]["examples"]
    assert reaut["token_invalido"]["value"]["error"]["codigo"] == "TOKEN_INVALIDO"
    assert (
        reaut["reautenticacion_fallida"]["value"]["error"]["codigo"]
        == "REAUTENTICACION_FALLIDA"
    )
    ingreso = doc["components"]["responses"]["AutenticacionFallida"]["content"]["application/json"]["example"]
    assert ingreso["error"]["mensaje"] == "No se pudo iniciar sesión."
    assert "REAUTENTICACION_FALLIDA" in esquema(doc, "Error")["properties"]["error"]["properties"]["codigo"]["enum"]

    assert esquema(doc, "Reautenticacion")["required"] == ["contrasena", "codigo_totp"]
    assert esquema(doc, "DatosAccess")["properties"]["step_up"]["enum"] == [False]
    assert esquema(doc, "DatosAccess")["properties"]["expira_en"]["enum"] == [900]
    assert esquema(doc, "DatosStepUp")["properties"]["expira_en"]["enum"] == [300]
    assert esquema(doc, "DatosStepUp")["properties"]["step_up"]["enum"] == [True]
    assert "refresh" not in esquema(doc, "DatosStepUp")["properties"]
    assert "refresh" not in esquema(doc, "DatosAccess")["properties"]


def test_el_ingreso_solo_entrega_jwt_con_la_cuenta_lista():
    doc = contrato()
    resultado = esquema(doc, "ResultadoIngreso")
    nombres = [ref["$ref"].rsplit("/", 1)[-1] for ref in resultado["oneOf"]]
    assert nombres == ["DatosTokens", "DatosCambioObligatorio", "DatosSoloEnrolamiento"]
    solo = esquema(doc, "DatosSoloEnrolamiento")
    assert solo["properties"]["requiere_cambio_contrasena"]["enum"] == [False]
    assert solo["properties"]["requiere_enrolamiento"]["enum"] == [True]
    cambio = esquema(doc, "DatosCambioObligatorio")
    assert cambio["properties"]["requiere_cambio_contrasena"]["enum"] == [True]
    assert cambio["properties"]["requiere_enrolamiento"]["enum"] == [True]
    assert "access" not in cambio["properties"]
    assert "refresh" not in cambio["properties"]
    assert "secreto_totp" not in cambio["properties"]
    assert "secreto_totp" not in esquema(doc, "DatosTokens")["properties"]
    assert esquema(doc, "DatosEnrolado")["required"] == ["secreto_totp", "ticket_confirmacion"]
    assert "access" not in esquema(doc, "DatosEnrolado")["properties"]


def test_el_token_no_viaja_en_la_url_ni_hay_llaves_en_el_archivo():
    doc = contrato()
    wss = doc["x-retiro-wss"]
    assert wss["token_en_la_url"] is False
    assert wss["espera_segundos"] == 5
    assert wss["cierre_si_falla"] == 4001
    assert wss["primer_mensaje"] == {"evento": "auth", "token": "<access>"}
    assert wss["respuesta"] == {"evento": "auth.ok"}
    # Los únicos parámetros son estos: ninguno lleva una credencial.
    assert [(p["name"], p["in"]) for p in _parametros(doc)] == [
        ("estado", "query"), ("rol", "query"), ("institucion_id", "query"), ("pagina", "query"),
        ("usuario_id", "path"), ("usuario_id", "path"), ("usuario_id", "path"),
    ]
    texto = json.dumps(doc)
    assert "?token=" not in texto
    assert "BEGIN PRIVATE" not in texto
    assert "BEGIN PUBLIC" not in texto


def test_politica_de_contrasena_en_los_dos_cambios():
    doc = contrato()
    politica = esquema(doc, "ContrasenaNueva")
    assert politica["minLength"] == 10
    assert politica["maxLength"] == 64
    for nombre in ("CambioTemporal", "ConfirmacionRecuperacion"):
        assert esquema(doc, nombre)["properties"]["nueva_contrasena"]["$ref"].endswith(
            "/ContrasenaNueva"
        )
    assert esquema(doc, "Ingreso")["properties"]["codigo_totp"]["pattern"] == "^[0-9]{6}$"


def test_jwt_md_dice_lo_mismo_que_el_openapi():
    texto = JWT.read_text(encoding="utf-8")
    assert "15 minutos | 900" in texto
    assert "7 días | 604800" in texto
    assert "5 minutos | 300" in texto
    duraciones = contrato()["x-retiro-duraciones"]
    assert esquema(contrato(), "DatosTokens")["properties"]["expira_en"]["enum"] == [
        duraciones["access_segundos"]
    ]
    assert esquema(contrato(), "DatosAccess")["properties"]["expira_en"]["enum"] == [
        duraciones["access_segundos"]
    ]
    assert esquema(contrato(), "DatosStepUp")["properties"]["expira_en"]["enum"] == [
        duraciones["step_up_segundos"]
    ]
    assert "4001" in texto
    assert "jti_revocado:<jti>" in texto
    assert "WWW-Authenticate: Bearer" in texto
    assert "confirmar-enrolamiento" in texto
    assert "no cambia la contraseña que ya eligió" in texto
    assert '{"evento": "auth", "token": "<access>"}' in texto
    assert "auth.ok" in texto
    assert "JWT_PRIVATE_KEY_PATH" in texto
    assert "JWT_PUBLIC_KEY_PATH" in texto
    assert "Ninguna llave se commitea." in texto
    assert "posterior al reloj del servicio" in texto
    arquitectura = (RAIZ / "docs" / "microservices-architecture.md").read_text(
        encoding="utf-8"
    )
    assert "inyectada por variable de entorno" not in arquitectura
    assert "JWT_PUBLIC_KEY_PATH" in arquitectura
    assert "jwt_public.pem" not in texto
    assert "vive en el repo" not in texto
    assert "PENDIENTE" in texto
    for claim in CLAIMS:
        assert f'"{claim}"' in texto
    for rol in ROLES:
        assert rol in texto


def test_gitignore_no_versiona_llaves_y_el_readme_no_manda_el_token_en_la_url():
    gitignore = GITIGNORE.read_text(encoding="utf-8")
    assert "shared/keys/" in gitignore
    assert "*.pem" in gitignore
    assert ".env" in gitignore
    assert "!.env.example" in gitignore

    readme = " ".join(README_WS.read_text(encoding="utf-8").split())
    assert "WS /ws/notificaciones/?token=" not in readme
    assert "No va en la URL" in readme
    assert "4001" in readme
    assert "no usa el query string como credencial" in readme
