"""Exercise the Pi's serial packet parser and dashboard HTTP interface."""

import json
from pathlib import Path
import sys
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
from dashboard import make_server
from lora import LoraReceiver, PACKET_TIMEOUT, parse_packet


class LoraTests(unittest.TestCase):
    def setUp(self):
        self.packet = dict(protocol=1, flags=3, satellites=10, latitudeE7=320000000,
                           longitudeE7=-950000000, session=2, sample=1, utc=9000,
                           hdop100=95, errorCm=120, batteryMv=3900, rssi=-72, snr=10.5)

    def test_packet(self):
        status = parse_packet(json.dumps(self.packet).encode())
        self.assertTrue(status["trusted"])
        self.assertEqual(status["longitude"], -95)
        self.assertEqual(status["sample"], "2:1")
        self.assertEqual(status["horizontalErrorM"], 1.2)

    def test_invalid_or_untrusted(self):
        self.assertIsNone(parse_packet(b"LORA RECEIVER READY"))
        self.assertIsNone(parse_packet(json.dumps(dict(self.packet, latitudeE7=910000000))))
        self.assertIsNone(parse_packet(json.dumps(dict(self.packet, snr=float("nan")))))
        status = parse_packet(json.dumps(dict(self.packet, flags=1)))
        self.assertTrue(status["receiverFix"])
        self.assertFalse(status["trusted"])

    def test_fresh_and_stale_status(self):
        receiver = LoraReceiver("test")
        with make_server("dogtracker.local", 0, receiver=receiver) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(url, timeout=2) as homepage:
                    self.assertIn(b"data-lora-base data-direct-wifi", homepage.read())
                status = parse_packet(json.dumps(self.packet))
                receiver._packet = (time.monotonic(), status)
                with urlopen(url + "/api/status", timeout=2) as response:
                    self.assertEqual(json.load(response)["sample"], "2:1")
                receiver._packet = (time.monotonic() - PACKET_TIMEOUT, status)
                with self.assertRaises(HTTPError) as failure:
                    urlopen(url + "/api/status", timeout=2)
                with failure.exception as response:
                    self.assertEqual(response.code, 503)
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
