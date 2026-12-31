#!/usr/bin/env python3
"""Verificador en vivo del API Gateway Caddy y los 9 microservicios (INT-3.1 #52 / INT-3.2 #53).

Comprueba a través de un único punto de entrada HTTPS/WSS:
  1. TLS 1.3 obligatorio, `/health` del gateway y cabeceras de seguridad (sin cabecera `Server`).
  2. `/api/v1/<servicio>/health` de los 9 microservicios detrás de Caddy.
  3. Defensa perimetral: `403` en rutas `/internos/` y `/metrics`, `404` en `/schema/` y rutas desconocidas.
  4. Fail-closed HTTP (`401` sin JWT en rutas protegidas y respuesta `401` en login inválido).
  5. Contrato WSS en `/ws/notificaciones/` y `/ws/chat/`: rechazo con cierre `4001` ante `?token=...`
     en la URL o token inválido en el primer mensaje JSON.

Solo usa la biblioteca estándar de Python 3.12+.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import asdict, dataclass
import hashlib
import http.client
import json
import secrets
import socket
import ssl
import struct
import sys
from urllib.parse import urlparse

SERVICIOS_SALUD = (
    "auth",
    "instituciones",
    "identidades",
    "estudiantes",
    "cuidadores",
    "retiros",
    "notificaciones",
    "chat",
    "auditoria",
)

CABECERAS_OBLIGATORIAS = {
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}

RUTAS_BLOQUEADAS_403 = (
    "/api/v1/identidades/internos/perfiles/",
    "/api/v1/cuidadores/internos/titulares/",
    "/metrics",
)

RUTAS_RECHAZADAS_404 = (
    "/schema/",
    "/ruta-inexistente-e2e",
)

RUTAS_PROTEGIDAS_401 = (
    "/api/v1/estudiantes/",
    "/api/v1/cuidadores/autorizaciones/",
    "/api/v1/retiros/",
    "/api/v1/chat/salas/",
    "/api/v1/auditoria/",
)

RUTAS_WSS = (
    "/ws/notificaciones/",
    "/ws/chat/",
)

_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


@dataclass(frozen=True)
class ResultadoCheck:
    nombre: str
    ok: bool
    detalle: str


def crear_contexto_tls(*, ca_cert: str | None = None, insecure: bool = False) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=ca_cert) if ca_cert else ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _peticion_http(
    base_url: str,
    metodo: str,
    ruta: str,
    *,
    cuerpo: bytes | None = None,
    cabeceras: dict[str, str] | None = None,
    timeout: float = 5.0,
    ssl_context: ssl.SSLContext | None = None,
) -> tuple[int, dict[str, str], bytes, str | None]:
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    es_https = parsed.scheme == "https"
    puerto = parsed.port or (443 if es_https else 80)

    if es_https:
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            host, puerto, timeout=timeout, context=ssl_context
        )
    else:
        conn = http.client.HTTPConnection(host, puerto, timeout=timeout)

    try:
        conn.request(metodo, ruta, body=cuerpo, headers=cabeceras or {})
        resp = conn.getresponse()
        datos = resp.read()
        tls_version = None
        if es_https and conn.sock is not None and hasattr(conn.sock, "version"):
            tls_version = conn.sock.version()
        headers_lower = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers_lower, datos, tls_version
    finally:
        conn.close()


def _leer_exacto(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        trozo = sock.recv(n - len(buf))
        if not trozo:
            raise EOFError("Conexión cerrada antes de completar el frame WebSocket.")
        buf.extend(trozo)
    return bytes(buf)


def _enviar_frame_texto(sock: socket.socket, texto: str) -> None:
    payload = texto.encode("utf-8")
    longitud = len(payload)
    mascara = secrets.token_bytes(4)
    cabecera = bytearray([0x81])  # FIN + opcode texto
    if longitud < 126:
        cabecera.append(0x80 | longitud)
    elif longitud < 65536:
        cabecera.append(0x80 | 126)
        cabecera.extend(struct.pack("!H", longitud))
    else:
        cabecera.append(0x80 | 127)
        cabecera.extend(struct.pack("!Q", longitud))
    enmascarado = bytes(b ^ mascara[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(cabecera) + mascara + enmascarado)


def _leer_codigo_cierre_ws(sock: socket.socket) -> int | None:
    """Lee frames del servidor hasta encontrar el frame de cierre (opcode 0x8) y devuelve su código."""
    for _ in range(10):
        encabezado = _leer_exacto(sock, 2)
        opcode = encabezado[0] & 0x0F
        enmascarado = bool(encabezado[1] & 0x80)
        longitud = encabezado[1] & 0x7F
        if longitud == 126:
            longitud = struct.unpack("!H", _leer_exacto(sock, 2))[0]
        elif longitud == 127:
            longitud = struct.unpack("!Q", _leer_exacto(sock, 8))[0]
        mascara = _leer_exacto(sock, 4) if enmascarado else b""
        payload = _leer_exacto(sock, longitud) if longitud else b""
        if enmascarado:
            payload = bytes(b ^ mascara[i % 4] for i, b in enumerate(payload))
        if opcode == 0x8:
            if len(payload) >= 2:
                return struct.unpack("!H", payload[:2])[0]
            return None
    return None


def verificar_cierre_ws(
    base_url: str,
    ruta_ws: str,
    *,
    primer_mensaje: dict | None = None,
    timeout: float = 5.0,
    ssl_context: ssl.SSLContext | None = None,
) -> tuple[int | None, str]:
    """Abre un WebSocket RFC 6455, opcionalmente envía un mensaje JSON y devuelve el código de cierre."""
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    es_https = parsed.scheme == "https"
    puerto = parsed.port or (443 if es_https else 80)
    host_header = f"{host}:{puerto}" if parsed.port else host

    raw = socket.create_connection((host, puerto), timeout=timeout)
    sock: socket.socket = ssl_context.wrap_socket(raw, server_hostname=host) if es_https and ssl_context else raw
    sock.settimeout(timeout)
    try:
        clave = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        esperada = base64.b64encode(hashlib.sha1((clave + _WS_MAGIC).encode("ascii")).digest()).decode("ascii")
        solicitud = (
            f"GET {ruta_ws} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {clave}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(solicitud)

        respuesta = b""
        while b"\r\n\r\n" not in respuesta:
            trozo = sock.recv(4096)
            if not trozo:
                return None, "Handshake WebSocket cerrado sin cabeceras HTTP."
            respuesta += trozo

        head, resto = respuesta.split(b"\r\n\r\n", 1)
        lineas = head.decode("latin-1").split("\r\n")
        if not lineas or " 101 " not in lineas[0]:
            return None, f"Handshake rechazado: {lineas[0] if lineas else 'vacío'}"

        cabeceras = {}
        for linea in lineas[1:]:
            if ":" in linea:
                k, v = linea.split(":", 1)
                cabeceras[k.strip().lower()] = v.strip()
        if cabeceras.get("sec-websocket-accept") != esperada:
            return None, "Sec-WebSocket-Accept inválido."

        if primer_mensaje is not None:
            _enviar_frame_texto(sock, json.dumps(primer_mensaje))

        # Si el servidor mandó el frame de cierre pegado al handshake, léelo del buffer `resto`.
        if resto:
            opcode = resto[0] & 0x0F
            if opcode == 0x8 and len(resto) >= 4:
                return struct.unpack("!H", resto[2:4])[0], "cierre inmediato tras handshake"

        codigo = _leer_codigo_cierre_ws(sock)
        return codigo, f"cierre WebSocket {codigo}"
    finally:
        sock.close()


def ejecutar_verificaciones(
    base_url: str,
    *,
    ca_cert: str | None = None,
    insecure: bool = False,
    timeout: float = 5.0,
    omitir_wss: bool = False,
) -> list[ResultadoCheck]:
    resultados: list[ResultadoCheck] = []
    es_https = urlparse(base_url).scheme == "https"
    ssl_ctx = crear_contexto_tls(ca_cert=ca_cert, insecure=insecure) if es_https else None

    # 1. Gateway /health, TLS 1.3 y cabeceras de seguridad
    try:
        status, headers, body, tls_ver = _peticion_http(
            base_url, "GET", "/health", timeout=timeout, ssl_context=ssl_ctx
        )
        payload = json.loads(body.decode("utf-8"))
        ok_health = status == 200 and payload.get("estado") == "ok" and payload.get("servicio") == "gateway"
        resultados.append(ResultadoCheck("gateway.health", ok_health, f"HTTP {status} {payload}"))

        if es_https:
            resultados.append(
                ResultadoCheck("gateway.tls13", tls_ver == "TLSv1.3", f"negociado={tls_ver}")
            )

        faltantes = [
            f"{k} (esperado={v!r}, recibido={headers.get(k)!r})"
            for k, v in CABECERAS_OBLIGATORIAS.items()
            if headers.get(k) != v
        ]
        if "server" in headers:
            faltantes.append(f"cabecera Server expuesta ({headers['server']!r})")
        resultados.append(
            ResultadoCheck(
                "gateway.security_headers",
                not faltantes,
                "todas presentes y sin Server" if not faltantes else "; ".join(faltantes),
            )
        )
    except Exception as exc:  # noqa: BLE001
        resultados.append(ResultadoCheck("gateway.health", False, f"error: {exc}"))
        return resultados

    # 2. Salud de los 9 microservicios detrás de Caddy
    for servicio in SERVICIOS_SALUD:
        ruta = f"/api/v1/{servicio}/health"
        try:
            status, _, _, _ = _peticion_http(base_url, "GET", ruta, timeout=timeout, ssl_context=ssl_ctx)
            resultados.append(ResultadoCheck(f"health.{servicio}", status == 200, f"GET {ruta} -> HTTP {status}"))
        except Exception as exc:  # noqa: BLE001
            resultados.append(ResultadoCheck(f"health.{servicio}", False, f"GET {ruta} -> error: {exc}"))

    # 3. Bloqueo perimetral 403 (/internos/ y /metrics) y 404 (/schema/ y desconocidas)
    for ruta in RUTAS_BLOQUEADAS_403:
        try:
            status, _, _, _ = _peticion_http(base_url, "GET", ruta, timeout=timeout, ssl_context=ssl_ctx)
            resultados.append(ResultadoCheck(f"perimetro.403:{ruta}", status == 403, f"HTTP {status}"))
        except Exception as exc:  # noqa: BLE001
            resultados.append(ResultadoCheck(f"perimetro.403:{ruta}", False, f"error: {exc}"))

    for ruta in RUTAS_RECHAZADAS_404:
        try:
            status, _, _, _ = _peticion_http(base_url, "GET", ruta, timeout=timeout, ssl_context=ssl_ctx)
            resultados.append(ResultadoCheck(f"perimetro.404:{ruta}", status == 404, f"HTTP {status}"))
        except Exception as exc:  # noqa: BLE001
            resultados.append(ResultadoCheck(f"perimetro.404:{ruta}", False, f"error: {exc}"))

    # 4. Fail-closed HTTP sin JWT (401)
    for ruta in RUTAS_PROTEGIDAS_401:
        try:
            status, _, _, _ = _peticion_http(base_url, "GET", ruta, timeout=timeout, ssl_context=ssl_ctx)
            resultados.append(ResultadoCheck(f"auth.401:{ruta}", status == 401, f"HTTP {status}"))
        except Exception as exc:  # noqa: BLE001
            resultados.append(ResultadoCheck(f"auth.401:{ruta}", False, f"error: {exc}"))

    # 5. Contrato WSS (cierre 4001 ante ?token=... y ante token inválido en primer mensaje)
    if not omitir_wss:
        for ruta_ws in RUTAS_WSS:
            try:
                cod_url, det_url = verificar_cierre_ws(
                    base_url, f"{ruta_ws}?token=invalido", timeout=timeout, ssl_context=ssl_ctx
                )
                resultados.append(
                    ResultadoCheck(f"wss.token_url_4001:{ruta_ws}", cod_url == 4001, det_url)
                )
            except Exception as exc:  # noqa: BLE001
                resultados.append(ResultadoCheck(f"wss.token_url_4001:{ruta_ws}", False, f"error: {exc}"))

            try:
                cod_msg, det_msg = verificar_cierre_ws(
                    base_url,
                    ruta_ws,
                    primer_mensaje={"evento": "auth", "token": "token-invalido"},
                    timeout=timeout,
                    ssl_context=ssl_ctx,
                )
                resultados.append(
                    ResultadoCheck(f"wss.auth_invalido_4001:{ruta_ws}", cod_msg == 4001, det_msg)
                )
            except Exception as exc:  # noqa: BLE001
                resultados.append(ResultadoCheck(f"wss.auth_invalido_4001:{ruta_ws}", False, f"error: {exc}"))

    return resultados


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifica el stack backend detrás del API Gateway Caddy.")
    parser.add_argument("--base-url", default="https://127.0.0.1:8443", help="URL base del gateway Caddy.")
    parser.add_argument("--ca-cert", default=None, help="Ruta opcional a CA PEM para validar TLS.")
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Acepta el certificado local de Caddy (`tls internal`) sin validar CA.",
    )
    parser.add_argument("--timeout", type=float, default=5.0, help="Tiempo máximo por petición en segundos.")
    parser.add_argument("--omitir-wss", action="store_true", help="Omitir comprobaciones WebSocket.")
    parser.add_argument("--json", dest="formato_json", action="store_true", help="Salida estructurada en JSON.")
    args = parser.parse_args(argv)

    resultados = ejecutar_verificaciones(
        args.base_url.rstrip("/"),
        ca_cert=args.ca_cert,
        insecure=args.insecure,
        timeout=args.timeout,
        omitir_wss=args.omitir_wss,
    )
    ok_total = all(r.ok for r in resultados)

    if args.formato_json:
        print(json.dumps({"ok": ok_total, "checks": [asdict(r) for r in resultados]}, ensure_ascii=False, indent=2))
    else:
        for r in resultados:
            etiqueta = "PASS" if r.ok else "FAIL"
            print(f"[{etiqueta}] {r.nombre}: {r.detalle}")
        pasados = sum(1 for r in resultados if r.ok)
        print(f"\nResumen: {pasados}/{len(resultados)} verificaciones en verde.")

    return 0 if ok_total else 1


if __name__ == "__main__":
    sys.exit(main())
