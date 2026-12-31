"""Pruebas unitarias del verificador E2E/resiliencia del gateway Caddy (#52, #53)."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "verificar_e2e_gateway.py"

_SPEC = importlib.util.spec_from_file_location("verificar_e2e_gateway", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
verificador = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = verificador
_SPEC.loader.exec_module(verificador)

_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _frame_cierre(codigo: int) -> bytes:
    return bytes([0x88, 0x02]) + struct.pack("!H", codigo)


def _crear_servidor_simulado(*, incluir_server_header: bool = False, fallo_salud: str | None = None, codigo_ws: int = 4001):
    class GatewaySimuladoHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):  # noqa: A002
            return

        def send_header(self, keyword, value):
            if keyword.lower() == "server" and not incluir_server_header:
                return
            super().send_header(keyword, value)

        def _cabeceras_seguridad(self):
            for k, v in verificador.CABECERAS_OBLIGATORIAS.items():
                self.send_header(k, v)

        def _enviar_json(self, codigo: int, cuerpo: dict):
            datos = json.dumps(cuerpo).encode("utf-8")
            self.send_response(codigo)
            self._cabeceras_seguridad()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)

        def do_GET(self):
            if self.headers.get("Upgrade", "").lower() == "websocket":
                clave = self.headers.get("Sec-WebSocket-Key", "")
                accept = base64.b64encode(hashlib.sha1((clave + _WS_MAGIC).encode("ascii")).digest()).decode("ascii")
                handshake = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
                self.connection.sendall(handshake)
                parsed = urlparse(self.path)
                if "token=" in parsed.query:
                    self.connection.sendall(_frame_cierre(codigo_ws))
                else:
                    # Leer primer frame enviado por el cliente y responder con cierre.
                    try:
                        self.connection.recv(4096)
                    except OSError:
                        pass
                    self.connection.sendall(_frame_cierre(codigo_ws))
                self.close_connection = True
                return

            if self.path == "/health":
                self._enviar_json(200, {"estado": "ok", "servicio": "gateway"})
                return

            for servicio in verificador.SERVICIOS_SALUD:
                if self.path == f"/api/v1/{servicio}/health":
                    codigo = 503 if servicio == fallo_salud else 200
                    self._enviar_json(codigo, {"estado": "ok" if codigo == 200 else "error", "servicio": servicio})
                    return

            if self.path in verificador.RUTAS_BLOQUEADAS_403:
                self._enviar_json(403, {"detalle": "Ruta interna no accesible desde el gateway."})
                return

            if self.path in verificador.RUTAS_PROTEGIDAS_401:
                self._enviar_json(401, {"detalle": "No autenticado."})
                return

            self._enviar_json(404, {"detalle": "Ruta no encontrada."})

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), GatewaySimuladoHandler)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    return servidor, f"http://127.0.0.1:{servidor.server_port}"


def test_verificador_e2e_pasa_contra_gateway_conforme():
    servidor, url = _crear_servidor_simulado()
    try:
        resultados = verificador.ejecutar_verificaciones(url, timeout=2.0)
        fallos = [r for r in resultados if not r.ok]
        assert not fallos, f"Fallos inesperados: {fallos}"
        nombres = {r.nombre for r in resultados}
        assert "gateway.health" in nombres
        assert "gateway.security_headers" in nombres
        assert "health.chat" in nombres
        assert "wss.token_url_4001:/ws/chat/" in nombres
        assert "wss.auth_invalido_4001:/ws/notificaciones/" in nombres
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_verificador_detecta_caida_servicio_cabecera_server_y_ws_incorrecto():
    servidor, url = _crear_servidor_simulado(incluir_server_header=True, fallo_salud="retiros", codigo_ws=1000)
    try:
        resultados = {r.nombre: r for r in verificador.ejecutar_verificaciones(url, timeout=2.0)}
        assert not resultados["gateway.security_headers"].ok
        assert "Server" in resultados["gateway.security_headers"].detalle
        assert not resultados["health.retiros"].ok
        assert not resultados["wss.token_url_4001:/ws/chat/"].ok
        assert not resultados["wss.auth_invalido_4001:/ws/notificaciones/"].ok
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_verificador_main_devuelve_codigo_salida_y_json(capsys):
    servidor, url = _crear_servidor_simulado()
    try:
        rc = verificador.main(["--base-url", url, "--json", "--timeout", "2"])
        assert rc == 0
        salida = json.loads(capsys.readouterr().out)
        assert salida["ok"] is True
        assert len(salida["checks"]) >= 20
    finally:
        servidor.shutdown()
        servidor.server_close()
