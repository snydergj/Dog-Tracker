#!/usr/bin/env python3
"""Serve Dog Tracker locally on the Pi and relay data from one Heltec."""

import argparse
import http.client
import json
import re
import shutil
import subprocess
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from lora import LoraReceiver

ASSETS = Path(__file__).resolve().parents[1] / "dist"
FILES = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.mjs": ("app.mjs", "text/javascript"),
    "/gps.mjs": ("gps.mjs", "text/javascript"),
    "/geofence.mjs": ("geofence.mjs", "text/javascript"),
    "/leaflet.css": ("leaflet.css", "text/css"),
    "/leaflet.js": ("leaflet.js", "text/javascript"),
    "/leaflet-license.txt": ("leaflet-license.txt", "text/plain"),
}
MAX_FENCE_BYTES = 9000


class DashboardHandler(BaseHTTPRequestHandler):
    def reply(self, status, media_type, contents):
        self.send_response(status)
        self.send_header("Content-Type", f"{media_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(contents)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(contents)

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.server.receiver is not None and path == "/api/status":
            packet = self.server.receiver.status()
            if packet is None:
                self.reply(503, "application/json", b'{"error":"Waiting for LoRa telemetry"}')
            else:
                self.reply(200, "application/json", json.dumps(packet).encode())
            return
        if path in {"/api/status", "/api/fences"}:
            if self.server.receiver is not None:
                self.send_error(404)
            else:
                self.forward("GET", path)
            return
        if path not in FILES:
            self.send_error(404)
            return
        filename, media_type = FILES[path]
        contents = (ASSETS / filename).read_bytes()
        if path == "/":
            attributes = b"data-tracker-web"
            if self.server.receiver is not None:
                attributes += b" data-lora-base"
            if self.server.offline:
                attributes += b" data-direct-wifi"
            if self.server.pi_display:
                attributes += b" data-pi-display"
            contents = contents.replace(b'<html lang="en">', b'<html lang="en" ' + attributes + b">", 1)
        self.reply(200, media_type, contents)

    def do_POST(self):
        if self.server.receiver is not None or urlsplit(self.path).path != "/api/fences":
            self.send_error(404)
            return
        if (self.headers.get("X-Tracker-Fence") != "1" or
                self.headers.get_content_type() != "application/json"):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_error(411)
            return
        if not 0 < length <= MAX_FENCE_BYTES:
            self.send_error(413)
            return
        self.forward("POST", "/api/fences", self.rfile.read(length))

    def forward(self, method, path, body=None):
        connection = http.client.HTTPConnection(self.server.tracker, timeout=2.5)
        headers = {"Content-Type": "application/json", "X-Tracker-Fence": "1"} if body is not None else {}
        try:
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                contents = response.read(16385)
                if len(contents) > 16384:
                    raise ValueError("Tracker response too large")
                status = response.status
        except (OSError, http.client.HTTPException, ValueError):
            status = 503
            contents = json.dumps({"error": "Tracker unavailable"}).encode()
        finally:
            connection.close()
        self.reply(status, "application/json", contents)

    def log_request(self, code="-", size="-"):
        if str(code).startswith("4"):
            super().log_request(code, size)


def make_server(tracker, port, offline=False, receiver=None, pi_display=False):
    def handler(*args):
        args[0].settimeout(4)
        return DashboardHandler(*args)

    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.tracker = tracker
    server.receiver = receiver
    server.offline = offline or receiver is not None or tracker == "192.168.4.1"
    server.pi_display = pi_display
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    connection = parser.add_mutually_exclusive_group()
    connection.add_argument("--tracker", default="dogtracker.local", help="Heltec IPv4 address or local hostname")
    connection.add_argument("--serial", metavar="DEVICE", help="USB serial device of the LoRa base station")
    parser.add_argument("--port", type=int, default=8787, help="Dashboard port on this Pi")
    parser.add_argument("--offline", action="store_true", help="Start with the offline basemap")
    parser.add_argument("--kiosk", action="store_true", help="Launch the full-screen touchscreen dashboard")
    options = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", options.tracker):
        parser.error("--tracker takes a hostname or IPv4 address without http:// or a port")
    if not 1 <= options.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    if options.kiosk and not chromium:
        parser.error("Chromium was not found. Install chromium or omit --kiosk.")
    receiver = None
    if options.serial:
        try:
            import serial  # noqa: F401
        except ImportError:
            parser.error("Install python3-serial to use the LoRa base station")
        receiver = LoraReceiver(options.serial)
    with (receiver or nullcontext()), make_server(
        options.tracker, options.port, options.offline, receiver, pi_display=options.kiosk
    ) as server:
        url = f"http://127.0.0.1:{options.port}/"
        print(f"Dog Tracker is available at {url}", flush=True)
        if options.kiosk:
            subprocess.Popen([chromium, "--kiosk", "--no-first-run", "--noerrdialogs", url])
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
