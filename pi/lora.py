"""USB receiver for the Dog Tracker LoRa base station."""

import json
import secrets
import threading
import time
import struct

PACKET_TIMEOUT = 10
MAX_LINE = 384
NOTICE_SECONDS = 4


def open_serial(path, timeout=0.5):
    import serial

    port = serial.Serial(port=None, baudrate=115200, timeout=timeout, write_timeout=2, exclusive=True)
    port.dtr = False
    port.rts = False
    port.port = path
    port.open()
    return port


def parse_packet(raw):
    def bounded_int(field, low, high):
        value = packet[field]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(field)
        return value

    def bounded_number(field, low, high):
        value = packet[field]
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(field)
        return value

    try:
        packet = json.loads(raw)
        if not isinstance(packet, dict):
            return None
        bounded_int("protocol", 1, 1)
        flags = bounded_int("flags", 0, 15)
        session = bounded_int("session", 1, 0xffffff)
        sample = bounded_int("sample", 0, 0xffffffff)
        return {
            "receiverFix": bool(flags & 1),
            "trusted": (flags & 3) == 3,
            "accuracyPending": bool(flags & 4),
            "latitude": bounded_int("latitudeE7", -900000000, 900000000) / 1e7,
            "longitude": bounded_int("longitudeE7", -1800000000, 1800000000) / 1e7,
            "sample": f"{session}:{sample}",
            "utc": bounded_int("utc", -1, 86399),
            "satellites": bounded_int("satellites", -1, 127),
            "hdop": bounded_int("hdop100", 0, 65535) / 100,
            "horizontalErrorM": bounded_int("errorCm", 0, 65535) / 100,
            "batteryMv": bounded_int("batteryMv", 0, 4350),
            "rssi": bounded_number("rssi", -200, 50),
            "snr": bounded_number("snr", -40, 40),
            "fenceControl": packet.get("fenceControl") is True,
            "fenceDistance": packet.get("fenceDistance") is True,
            "fenceSync": packet.get("fenceSync") is True,
            "offlineFence": bool(flags & 8),
        }
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


class LoraReceiver:
    def __init__(self, path):
        self.path = path
        self._packet = None
        self.error = None
        self._commands = threading.Lock()
        self._command = None
        self._command_result_at = None
        self._fence = None
        self._reported_fence = None
        self._sync = None
        self.sync_status = "Collar fences have not been synced this session."
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._read, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()

    def status(self):
        last = self._packet
        if last is None or time.monotonic() - last[0] >= PACKET_TIMEOUT:
            return None
        return last[1]

    def signal(self, action):
        if action not in ("beep", "vibrate", "return") or self.status() is None:
            return False
        with self._commands:
            now = time.monotonic()
            if self._command and now - self._command[2] < 5:
                return False
            self._command = (secrets.randbelow(0xffffff) + 1, action, now, "Queued")
            self._command_result_at = None
            return True

    def set_fence(self, packet, state, distance=None):
        if not packet.get("fenceControl"):
            return
        with self._commands:
            if self._packet is not None and packet is self._packet[1] and packet is not self._reported_fence:
                self._fence = (packet, state, distance)

    def sync_fences(self, fences, base, enabled):
        packet = self.status()
        if not packet or not packet.get("fenceSync"):
            self.sync_status = "Connect a base with fence-transfer firmware."
            return False
        origin = [round(v * 1e7) for v in base] if base else [2147483647, 2147483647]
        data = bytearray(struct.pack("<BBBBii", 1, len(fences), enabled, 0, *origin))
        for fence in fences:
            circle = fence.get("shape") == "circle"
            points = [fence["center"]] if circle else fence["points"]
            data.extend(struct.pack("<BBf", fence["mode"] == "outside", len(points),
                                    fence["radiusFeet"] if circle else 0))
            for point in points:
                data.extend(struct.pack("<ii", *(round(v * 1e7) for v in point)))
        with self._commands:
            if self._sync is not None:
                return False
            self._sync = [secrets.randbelow(0xffffff) + 1, bytes(data), 0, 0]
            self.sync_status = "Sending fences to collar…"
        return True

    def recent(self, packet):
        last = self._packet
        return last is not None and packet is last[1] and time.monotonic() - last[0] < 5

    def command_status(self):
        with self._commands:
            if self._command is None:
                return ""
            _, _, started, status = self._command
            now = time.monotonic()
            if self._command_result_at is not None and now - self._command_result_at >= NOTICE_SECONDS:
                return ""
            if status in ("Queued", "Sent to base") and now - started >= 7:
                return "No command response from USB base" if now - started < 7 + NOTICE_SECONDS else ""
            return status

    def _write_command(self, port):
        with self._commands:
            if self._sync:
                identifier, data, offset, sent = self._sync
                if sent and time.monotonic() - sent > 25:
                    self.sync_status = "Transfer failed. Keep the collar nearby and retry."
                    self._sync = None
                elif not sent:
                    chunk = data[offset:offset + 16].hex()
                    port.write(f"\nLORA SYNC {identifier} {len(data)} {offset} {chunk}\n".encode("ascii"))
                    self._sync[3] = time.monotonic()
            if self._fence:
                packet, state, distance = self._fence
                current = self._packet
                if current is not None and packet is current[1] and time.monotonic() - current[0] < 0.8:
                    session, sample = packet["sample"].split(":")
                    suffix = f" {round(distance)}" if packet.get("fenceDistance") and distance is not None else ""
                    port.write(f"\nLORA FENCE {session} {sample} {state.upper()}{suffix}\n".encode("ascii"))
                    self._reported_fence = packet
                self._fence = None
            if self._command:
                identifier, action, started, status = self._command
                if status == "Queued" and time.monotonic() - started < 4:
                    port.write(f"\nLORA SIGNAL {action.upper()} {identifier}\n".encode("ascii"))
                    self._command = (identifier, action, started, "Sent to base")

    def _read_command_result(self, line):
        _, sync_marker, sync_result = bytes(line).rpartition(b"LORA SYNC ")
        sync_parts = sync_result.split()
        if sync_marker and len(sync_parts) == 3 and all(p.isdigit() for p in sync_parts[:2]):
            with self._commands:
                if self._sync and [int(p) for p in sync_parts[:2]] == [self._sync[0], self._sync[2]]:
                    if sync_parts[2] != b"OK":
                        self.sync_status = "Collar rejected the transfer. Previous fences remain active."
                        self._sync = None
                    else:
                        self._sync[2] += min(16, len(self._sync[1]) - self._sync[2])
                        self._sync[3] = 0
                        self.sync_status = f"Sending fences · {self._sync[2] * 100 // len(self._sync[1])}%"
                        if self._sync[2] == len(self._sync[1]):
                            self.sync_status = "Collar confirmed fences saved for offline use."
                            self._sync = None
            return
        _, marker, result = bytes(line).rpartition(b"LORA RESULT ")
        parts = result.split()
        if not marker or len(parts) != 2 or not parts[0].isdigit():
            return
        status = {b"OK": "Collar confirmed output", b"DISABLED": "Collar output is disabled",
                  b"BUSY": "Collar is busy", b"EXPIRED": "Base received command · no collar reply",
                  b"PAUSED": "Return cue paused"}.get(parts[1])
        with self._commands:
            if status and self._command and int(parts[0]) == self._command[0]:
                self._command = (*self._command[:3], status)
                self._command_result_at = time.monotonic()

    def _read(self):
        while not self._stop.is_set():
            try:
                with open_serial(self.path, timeout=0.07) as port:
                    self.error = None
                    line = bytearray()
                    dropping = False
                    while not self._stop.is_set():
                        self._write_command(port)
                        chunk = port.read_until(b"\n", MAX_LINE - len(line))
                        if dropping:
                            dropping = not chunk.endswith(b"\n")
                            continue
                        line.extend(chunk)
                        if line.endswith(b"\n"):
                            packet = parse_packet(line)
                            if packet is not None:
                                self._packet = (time.monotonic(), packet)
                            else:
                                self._read_command_result(line)
                            line.clear()
                        elif len(line) == MAX_LINE:
                            line.clear()
                            dropping = True
            except OSError as error:
                self.error = str(error)
                self._packet = None
                self._stop.wait(1)
