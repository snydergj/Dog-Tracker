"""Regression tests for saved fence presets and received-fix confirmation."""

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
from geofence import (
    FEET_PER_DEGREE, FenceMonitor, ReturnWarnings, boundary_feet, load_base_point,
    load_presets, save_base_point, save_presets, validate,
)
from lora import LoraReceiver


class NativeFencesTest(unittest.TestCase):
    circle = dict(name="Yard", shape="circle", mode="inside", center=[32, -95], radiusFeet=100)

    def test_preset_roundtrip_and_geometry(self):
        self.assertTrue(validate(self.circle))
        self.assertEqual(boundary_feet(self.circle, [32, -95]), -100)
        points = [[32, -95], [32, -94.999], [32.001, -94.999], [32.001, -95]]
        polygon = dict(name="Yard", mode="inside", shape="polygon", points=points)
        self.assertTrue(validate(polygon))
        self.assertFalse(validate(dict(polygon, points=[points[i] for i in (0, 2, 1, 3)])))
        self.assertLess(boundary_feet(polygon, [32.0005, -94.9995]), 0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fences.json"
            save_presets([self.circle, polygon], 1, path)
            self.assertEqual(load_presets(path), ([self.circle, polygon], 1, -1))

    def test_nested_keep_out_preserves_legacy_presets_and_alerts(self):
        zone = dict(self.circle, name="Garden", radiusFeet=25, mode="outside")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fences.json"
            path.write_text(json.dumps({"presets": [self.circle, zone], "active": 0}), encoding="utf-8")
            self.assertEqual(load_presets(path), ([self.circle, zone], 0, -1))
            save_presets([self.circle, zone], 0, path, keep_out=1)
            self.assertEqual(load_presets(path), ([self.circle, zone], 0, 1))

        main, extra = FenceMonitor(), FenceMonitor()
        packet = dict(trusted=True, accuracyPending=False, horizontalErrorM=2, latitude=32, longitude=-95)
        for count in range(2):
            sample = dict(packet, sample=str(count))
            self.assertEqual(main.sample(self.circle, sample, count * 3), ("100.0 ft inside fence", 0))
            message, level = extra.sample(zone, sample, count * 3)
        self.assertEqual((message, level), ("25.0 ft inside keep-out zone", 4))
        self.assertGreater(extra.priority, main.priority)

    def test_two_distinct_fixes_required(self):
        monitor = FenceMonitor()
        packet = dict(trusted=True, accuracyPending=False, horizontalErrorM=2,
                      latitude=32.001, longitude=-95, sample="a")
        self.assertEqual(monitor.sample(self.circle, packet, 0)[1], 0)
        self.assertEqual(monitor.sample(self.circle, packet, 2)[1], 0)
        self.assertEqual(monitor.sample(self.circle, dict(packet, sample="b"), 3)[1], 4)
        self.assertEqual(monitor.sample(self.circle, dict(packet, sample="c"), 6)[1], 0)
        self.assertEqual(monitor.sample(self.circle, dict(packet, sample="d"), 9)[1], 0)
        monitor.sample(self.circle, None, 10)
        self.assertEqual(monitor.sample(self.circle, dict(packet, sample="e"), 11)[1], 0)

    def test_command_replies_match_requested_id(self):
        receiver = LoraReceiver("test")
        self.assertFalse(receiver.signal("beep"))
        import time
        receiver._packet = (time.monotonic(), {})
        self.assertTrue(receiver.signal("beep"))
        self.assertFalse(receiver.signal("vibrate"))
        identifier = receiver._command[0]
        receiver._read_command_result(f"LORA RESULT {identifier + 1} OK".encode())
        self.assertEqual(receiver.command_status(), "Queued")
        writes = []
        receiver._write_command(SimpleNamespace(write=writes.append))
        self.assertEqual(writes, [f"\nLORA SIGNAL BEEP {identifier}\n".encode()])
        receiver._command = (identifier, "beep", time.monotonic() - 8, "Sent to base")
        self.assertEqual(receiver.command_status(), "No command response from USB base")
        receiver._read_command_result(f"LORA RESULT {identifier} EXPIRED".encode())
        self.assertEqual(receiver.command_status(), "Base received command · no collar reply")
        reply = bytearray(f'{{"protocol":1,LORA RESULT {identifier} DISABLED'.encode())
        receiver._read_command_result(reply)
        self.assertEqual(receiver.command_status(), "Collar output is disabled")
        receiver._command_result_at -= 5
        self.assertEqual(receiver.command_status(), "")

    def test_approach_requires_sustained_movement_after_fix_loss(self):
        monitor = FenceMonitor()

        def reading(now, distance, error=1):
            packet = dict(trusted=True, accuracyPending=False, horizontalErrorM=error, sample=str(now),
                          latitude=32 + (100 + distance) / FEET_PER_DEGREE, longitude=-95)
            return monitor.sample(self.circle, packet, now)[1]

        self.assertEqual(reading(0, -15), 0)
        self.assertEqual(reading(3, -15), 0)
        self.assertGreater(monitor.priority, 0)
        self.assertEqual(reading(6, -50), 0)
        self.assertEqual(reading(9, -22), 0)
        self.assertEqual(reading(12, -14), 2)
        monitor.sample(self.circle, None, 13)
        self.assertEqual(reading(15, -14), 0)
        self.assertEqual(reading(18, -14), 0)
        self.assertEqual(reading(21, 100, error=4.1), 0)
        self.assertEqual(monitor.priority, 0)
        self.assertEqual(reading(24, 100, error=7), 0)
        self.assertEqual(monitor.priority, 0)
        self.assertEqual(reading(27, 100), 0)
        self.assertEqual(reading(30, 100), 4)

    def test_fence_status_is_tied_to_fresh_receiver_packet(self):
        import time
        receiver = LoraReceiver("test")
        writes = []
        port = SimpleNamespace(write=writes.append)
        packet = dict(sample="2:31", fenceControl=True)
        receiver._packet = (time.monotonic(), packet)
        receiver.set_fence(packet, "outside")
        receiver._write_command(port)
        receiver.set_fence(packet, "outside")
        receiver._write_command(port)
        self.assertEqual(writes, [b"\nLORA FENCE 2 31 OUTSIDE\n"])
        stale = dict(sample="2:32", fenceControl=True)
        receiver._packet = (time.monotonic() - 1, stale)
        receiver.set_fence(stale, "inside")
        receiver._write_command(port)
        self.assertEqual(len(writes), 1)
        distance_packet = dict(sample="2:33", fenceControl=True, fenceDistance=True)
        receiver._packet = (time.monotonic(), distance_packet)
        receiver.set_fence(distance_packet, "inside", -42.2)
        receiver._write_command(port)
        self.assertEqual(writes[-1], b"\nLORA FENCE 2 33 INSIDE -42\n")

    def test_repeats_while_stalled_and_pauses_during_return(self):
        cues = ReturnWarnings()
        self.assertFalse(cues.due("a", 100, 10, False, 0))
        self.assertTrue(cues.due("b", 100, 10, True, 3))
        cues.sent(3)
        self.assertFalse(cues.due("c", 100, 10, True, 6))
        self.assertTrue(cues.due("d", 100, 10, True, 9))
        cues.sent(9)
        self.assertFalse(cues.due("e", 88, 10, True, 15))
        self.assertFalse(cues.due("f", 78, 10, True, 18))
        self.assertFalse(cues.due("g", 78, 10, True, 24))
        self.assertTrue(cues.due("h", 78, 10, True, 30))
        self.assertFalse(cues.due("i", None, 10, False, 36))

    def test_base_location_round_trips_independently_of_fences(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "base.json"
            self.assertIsNone(load_base_point(path))
            save_base_point((32, -95), path)
            self.assertEqual(load_base_point(path), [32, -95])

    def test_center_reports_the_saved_rule(self):
        packet = dict(trusted=True, accuracyPending=False, horizontalErrorM=2,
                      latitude=32, longitude=-95, sample="a")
        monitor = FenceMonitor()
        self.assertEqual(monitor.sample(self.circle, packet, 0), ("100.0 ft inside fence", 0))
        monitor.reset()
        keep_out = dict(self.circle, mode="outside")
        self.assertEqual(monitor.sample(keep_out, packet, 0),
                         ("100.0 ft inside keep-out zone · Checking crossing", 0))
        self.assertEqual(monitor.sample(keep_out, dict(packet, sample="b"), 3),
                         ("100.0 ft inside keep-out zone", 4))

    def test_fence_transfer_requires_every_matching_acknowledgment(self):
        import time
        receiver = LoraReceiver("test")
        receiver._packet = (time.monotonic(), {"fenceSync": True})
        self.assertTrue(receiver.sync_fences([self.circle], None, True))
        identifier = receiver._sync[0]
        writes = []
        while receiver._sync:
            offset = receiver._sync[2]
            receiver._write_command(SimpleNamespace(write=writes.append))
            receiver._read_command_result(f"LORA SYNC {identifier + 1} {offset} OK".encode())
            self.assertEqual(receiver._sync[2], offset)
            receiver._read_command_result(f"LORA SYNC {identifier} {offset} OK".encode())
        self.assertIn("confirmed", receiver.sync_status)
        self.assertEqual(len(writes), 2)
        self.assertTrue(receiver.sync_fences([self.circle], None, True))
        receiver._sync[3] = time.monotonic() - 26
        receiver._write_command(SimpleNamespace(write=writes.append))
        self.assertIsNone(receiver._sync)
        self.assertIn("failed", receiver.sync_status)


if __name__ == "__main__":
    unittest.main()
