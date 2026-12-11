"""USB receiver for the Dog Tracker LoRa base station."""

import json
import threading
import time

PACKET_TIMEOUT = 10
MAX_LINE = 384


def open_serial(path):
    import serial

    port = serial.Serial(port=None, baudrate=115200, timeout=0.5, write_timeout=2, exclusive=True)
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
        flags = bounded_int("flags", 0, 7)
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
        }
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


class LoraReceiver:
    def __init__(self, path):
        self.path = path
        self._packet = None
        self.error = None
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

    def _read(self):
        while not self._stop.is_set():
            try:
                with open_serial(self.path) as port:
                    self.error = None
                    line = bytearray()
                    dropping = False
                    while not self._stop.is_set():
                        chunk = port.read_until(b"\n", MAX_LINE - len(line))
                        if dropping:
                            dropping = not chunk.endswith(b"\n")
                            continue
                        line.extend(chunk)
                        if line.endswith(b"\n"):
                            packet = parse_packet(line)
                            if packet is not None:
                                self._packet = (time.monotonic(), packet)
                            line.clear()
                        elif len(line) == MAX_LINE:
                            line.clear()
                            dropping = True
            except OSError as error:
                self.error = str(error)
                self._packet = None
                self._stop.wait(1)
