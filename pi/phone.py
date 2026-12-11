"""Opt-in LAN companion screen for the native Dog Tracker dashboard."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import secrets
import socket
import threading


ASSETS = Path(__file__).resolve().parents[1] / "dist"
FILES = {
    "/": ("remote.html", "text/html"),
    "/remote.mjs": ("remote.mjs", "text/javascript"),
    "/leaflet.css": ("leaflet.css", "text/css"),
    "/leaflet.js": ("leaflet.js", "text/javascript"),
}
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def lan_address(requested):
    if requested == "auto":
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.connect(("192.0.2.1", 9))
            requested = connection.getsockname()[0]
    address = ipaddress.IPv4Address(requested)
    if not any(address in network for network in LAN):
        raise ValueError("Phone view requires a private IPv4 address on the Pi")
    return str(address)


class PhoneView:
    def __init__(self, host, snapshot, signal):
        token = secrets.token_urlsafe(18)
        host = lan_address(host)

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(5)
                super().setup()

            def reply(self, status, media_type, body):
                self.send_response(status)
                self.send_header("Content-Type", media_type + "; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def same_host(self):
                return self.headers.get("Host") == f"{host}:{self.server.server_port}"

            def permitted(self):
                supplied = self.headers.get("Authorization", "").encode("utf-8")
                return self.same_host() and secrets.compare_digest(supplied, b"Bearer " + token.encode("ascii"))

            def do_GET(self):
                if not self.same_host():
                    return self.send_error(403)
                if self.path == "/api/status":
                    if not self.permitted():
                        return self.send_error(401)
                    return self.reply(200, "application/json", json.dumps(snapshot()).encode("utf-8"))
                asset = FILES.get(self.path)
                if asset is None:
                    return self.send_error(404)
                name, content_type = asset
                self.reply(200, content_type, (ASSETS / name).read_bytes())

            def do_POST(self):
                commands = {"/api/signal/beep": "beep", "/api/signal/vibrate": "vibrate"}
                if self.path not in commands:
                    return self.send_error(404)
                if not self.permitted() or self.headers.get("Origin") != f"http://{host}:{self.server.server_port}":
                    return self.send_error(403)
                sent = signal(commands[self.path])
                self.reply(202 if sent else 409, "application/json", b"{}")

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer((host, 8788), Handler)
        self.address = f"http://{host}:8788/#{token}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
