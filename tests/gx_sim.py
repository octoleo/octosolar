"""Tiny loopback GX peer. Uses real HTTPS, the MQTT WebSocket upgrade and MQTT 3.1.1."""

import base64
import hashlib
import json
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

PORTAL = "abbc01234567"
COOKIE = "VENUS_SESSION_ID=loopback-only"


class Peer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # A certificate probe closes the TLS socket without any HTTP data.
            pass

    def log_message(self, *args):
        pass

    def respond(self, code, headers=None):
        self.send_response(code)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if code != 101:
            self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        self.server.posts += 1
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if self.path == "/auth/login.php?page=/" and form == {
            "username": ["remoteconsole"], "password": ["local + test"],
        }:
            self.respond(302, {"Location": "/", "Set-Cookie": COOKIE + "; Path=/; Secure; HttpOnly"})
        else:
            self.respond(403)

    def do_GET(self):
        if self.headers.get("Cookie") != COOKIE:
            self.respond(403)
        elif self.path == "/auth/test.php":
            self.respond(200)
        elif self.path == "/websocket-mqtt" and self.headers.get("Sec-WebSocket-Protocol") == "mqtt":
            nonce = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            accept = base64.b64encode(hashlib.sha1(nonce.encode()).digest()).decode()
            self.respond(101, {"Connection": "Upgrade", "Upgrade": "websocket",
                               "Sec-WebSocket-Accept": accept, "Sec-WebSocket-Protocol": "mqtt"})
            self.close_connection = True
            self.connection.settimeout(15)
            try:
                self.exchange()
            except (ConnectionError, EOFError):
                pass
            except Exception as exc:
                self.server.errors.append(str(exc))
        else:
            self.respond(404)

    def receive(self):
        """Read a client frame containing one small MQTT packet."""
        header = self.rfile.read(2)
        if not header or header[0] == 0x88:
            raise EOFError
        if header[0] != 0x82 or not header[1] & 128:
            raise ValueError("expected masked binary WebSocket frame")
        size = header[1] & 127
        if size == 126:
            size = int.from_bytes(self.rfile.read(2), "big")
        key = self.rfile.read(4)
        packet = bytes(v ^ key[i % 4] for i, v in enumerate(self.rfile.read(size)))
        return packet[0], packet[3 if packet[1] & 128 else 2:]

    def send_packet(self, kind, data):
        packet = bytes([kind, len(data)]) + data
        if len(packet) >= 126:
            raise ValueError("oversized fixture packet")
        self.wfile.write(bytes([0x82, len(packet)]) + packet)

    def notify(self, topic, payload, retained=False):
        name = topic.encode()
        self.send_packet(0x30 + retained, len(name).to_bytes(2, "big") + name + payload)

    def exchange(self):
        server = self.server
        while True:
            kind, data = self.receive()
            if kind == 0x10:
                self.send_packet(0x20, b"\0\0")
            elif kind == 0x82:
                server.subscriptions.append(data[4:4 + int.from_bytes(data[2:4], "big")].decode())
                self.send_packet(0x90, data[:2] + (b"\x80" if server.deny else b"\0"))
            elif kind == 0xA2:
                self.send_packet(0xB0, data[:2])
            elif kind == 0xC0:
                self.send_packet(0xD0, b"")
            elif kind == 0xE0:
                return
            elif kind == 0x30:  # The transport must never retain control requests.
                end = 2 + int.from_bytes(data[:2], "big")
                name, payload = data[2:end].decode(), data[end:]
                action, portal, path = name.split("/", 2)
                if portal != PORTAL:
                    raise ValueError("unexpected portal")
                server.messages.append((name, payload))
                if action == "W":
                    if server.delay_write:
                        server.pending[path] = json.loads(payload)["value"]
                    elif not server.ignore_writes:
                        server.values[path] = json.loads(payload)["value"]
                elif action == "R" and path != "keepalive":
                    if path in server.values:
                        response = json.dumps({"value": server.values[path]}).encode()
                        self.notify(f"N/{PORTAL}/{path}", response, server.retained)
                        if path in server.pending:
                            server.values[path] = server.pending.pop(path)
                    elif path == "system/0/Removed":
                        self.notify(f"N/{PORTAL}/{path}", b"")
            else:
                raise ValueError(f"unexpected MQTT packet {kind:#x}")


def start_peer(case, directory):
    """Make a disposable self-signed certificate and serve only on loopback."""
    cert, key = directory / "cerbo.pem", directory / "cerbo.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                    "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-keyout", key, "-out", cert], check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Peer)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    server.values, server.errors, server.messages, server.subscriptions = {}, [], [], []
    server.ignore_writes = server.deny = server.retained = False
    server.pending, server.delay_write = {}, False
    server.posts = 0
    thread = threading.Thread(target=server.serve_forever, args=(0.025,), daemon=True)
    thread.start()
    case.addCleanup(case.assertEqual, server.errors, [])
    case.addCleanup(server.server_close)
    case.addCleanup(thread.join)
    case.addCleanup(server.shutdown)
    return server, cert
