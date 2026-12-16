"""Persistent polygon and circle presets and GPS-aware fence alerts."""

import json
from collections import deque
import math
import os
from pathlib import Path
import time

FENCE_PATH = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "dog-tracker" / "fences.json"
BASE_POINT_PATH = FENCE_PATH.with_name("base-point.json")
EARTH_CIRCUMFERENCE = 2 * math.pi * 6371008.8
FEET_PER_DEGREE = EARTH_CIRCUMFERENCE / (360 * 0.3048)
MAX_FENCE_ERROR_M = 6


def point_valid(point):
    return (isinstance(point, (list, tuple)) and len(point) == 2
            and all(type(value) in (float, int) for value in point)
            and -90 <= point[0] <= 90 and -180 <= point[1] <= 180)


def validate(preset):
    if not isinstance(preset, dict) or preset.get("mode") not in ("inside", "outside"):
        return False
    name = preset.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 30:
        return False
    if preset.get("shape") == "circle":
        radius = preset.get("radiusFeet")
        return type(radius) in (float, int) and 1 <= radius <= 100_000 and point_valid(preset.get("center"))
    points = preset.get("points")
    if not isinstance(points, list) or not 3 <= len(points) <= 40 or not all(map(point_valid, points)):
        return False
    if len({tuple(point) for point in points}) != len(points):
        return False
    if max(p[1] for p in points) - min(p[1] for p in points) >= 180:
        return False
    origin = points[0]
    area = 0
    for i, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
        area += orientation(origin, a, b)
        for j in range(i + 2, len(points)):
            if i == 0 and j == len(points) - 1:
                continue
            if intersects(a, b, points[j], points[(j + 1) % len(points)]):
                return False
    return abs(area) > 1e-12


def orientation(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def intersects(a, b, c, d):
    if any(max(min(a[i], b[i]), min(c[i], d[i])) > min(max(a[i], b[i]), max(c[i], d[i])) for i in (0, 1)):
        return False
    return orientation(a, b, c) * orientation(a, b, d) <= 0 and orientation(c, d, a) * orientation(c, d, b) <= 0


def load_presets(path=FENCE_PATH):
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], -1, -1
    if not isinstance(document, dict):
        raise ValueError("Invalid saved fences")
    presets, active = document.get("presets"), document.get("active")
    if not isinstance(presets, list) or len(presets) > 6 or not all(map(validate, presets)):
        raise ValueError("Invalid saved fences")
    if type(active) is not int or not -1 <= active < len(presets):
        raise ValueError("Invalid active fence")
    keep_out = document.get("keepOut", -1)
    if (type(keep_out) is not int or not -1 <= keep_out < len(presets)
            or (keep_out >= 0 and (keep_out == active or presets[keep_out]["mode"] != "outside"))):
        raise ValueError("Invalid extra keep-out zone")
    return presets, active, keep_out


def save_presets(presets, active, path=FENCE_PATH, *, keep_out=-1):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"presets": presets, "active": active, "keepOut": keep_out}), encoding="utf-8")
    temporary.replace(path)


def load_base_point(path=BASE_POINT_PATH):
    try:
        point = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not point_valid(point):
        raise ValueError("Invalid saved base location")
    return point


def save_base_point(point, path=BASE_POINT_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(point), encoding="utf-8")
    temporary.replace(path)


def boundary_feet(fence, point):
    latitude, longitude = point
    if fence.get("shape") == "circle":
        target = fence["center"]
        lat = math.radians(target[0] - latitude)
        lon = math.radians(target[1] - longitude)
        arc = math.sin(lat / 2) ** 2 + math.cos(math.radians(latitude)) * math.cos(math.radians(target[0])) * math.sin(lon / 2) ** 2
        return (EARTH_CIRCUMFERENCE / (math.pi * 0.3048)) * math.asin(math.sqrt(min(1, arc))) - fence["radiusFeet"]
    east_scale = FEET_PER_DEGREE * math.cos(math.radians(latitude))
    vertices = [(((lon - longitude + 180) % 360 - 180) * east_scale,
                 (lat - latitude) * FEET_PER_DEGREE) for lat, lon in fence["points"]]
    inside, nearest = False, math.inf
    for (x, y), (bx, by) in zip(vertices, vertices[1:] + vertices[:1]):
        dx, dy = bx - x, by - y
        length = dx * dx + dy * dy
        portion = max(0, min(1, -(x * dx + y * dy) / length)) if length else 0
        nearest = min(nearest, math.hypot(x + portion * dx, y + portion * dy))
        if (y > 0) != (by > 0) and x - y * dx / dy > 0:
            inside = not inside
    return -nearest if inside else nearest


class FenceMonitor:
    def __init__(self):
        self.reset()

    def reset(self):
        self.announced = 0
        self.lose_fix()

    def lose_fix(self):
        self.last_sample = None
        self.last_at = None
        self.outside_since = None
        self.outside_count = 0
        self.approach_since = None
        self.allowed_fixes = deque()
        self.priority = 0
        self.distance = self.margin = 0
        self.message = "Waiting for a reliable GPS fix"

    def sample(self, fence, packet, now=None):
        if not packet or not packet["trusted"] or packet["accuracyPending"]:
            self.lose_fix()
            return self.message, 0
        if self.last_sample == packet["sample"]:
            return self.message, 0
        now = time.monotonic() if now is None else now
        if self.last_at is None or now - self.last_at > 7:
            self.lose_fix()
        self.last_sample, self.last_at = packet["sample"], now
        distance = boundary_feet(fence, (packet["latitude"], packet["longitude"]))
        keep_out = fence["mode"] == "outside"
        if keep_out:
            distance = -distance
        error = packet["horizontalErrorM"]
        if error > MAX_FENCE_ERROR_M:
            self.lose_fix()
            self.message = "Waiting for better GPS accuracy"
            return self.message, 0
        margin = max(5, 2 * error / 0.3048) if error > 0 else 20
        self.distance, self.margin = distance, margin
        level = 0
        thresholds = (20, 10, 5, 0)
        if distance <= margin:
            self.outside_since, self.outside_count = None, 0
        if abs(distance) <= margin:
            self.approach_since = None
            self.message = f"{abs(distance):.1f} ft from boundary · GPS uncertainty overlaps"
            self.priority = 1
        elif distance > 0:
            self.approach_since = None
            self.allowed_fixes.clear()
            self.outside_since = now if self.outside_since is None else self.outside_since
            self.outside_count += 1
            confirmed = self.outside_count >= 2 and now - self.outside_since >= 2
            position = "inside keep-out zone" if keep_out else "outside fence"
            self.message = f"{distance:.1f} ft {position}" + ("" if confirmed else " · Checking crossing")
            level = 4 if confirmed else 0
            self.priority = 5 if confirmed else 4
        else:
            clearance = -distance - margin
            while self.announced and clearance > thresholds[self.announced - 1] + 3:
                self.announced -= 1
            near = sum(clearance <= threshold for threshold in thresholds[:3])
            self.priority = near
            position = "clear of keep-out zone" if keep_out else "inside fence"
            self.message = f"{-distance:.1f} ft {position}"
            if near:
                self.message += f" · Within {thresholds[near - 1]} ft after GPS margin"
            level = self.approach_level(distance, margin, near, now)
        if level <= self.announced:
            return self.message, 0
        self.announced = level
        return self.message, level

    def approach_level(self, distance, margin, near, now):
        while self.allowed_fixes and now - self.allowed_fixes[0][0] > 8:
            self.allowed_fixes.popleft()
        approaching = any(now - observed_at >= 2 and distance - previous > max(5, margin / 2)
                          for observed_at, previous in self.allowed_fixes)
        self.allowed_fixes.append((now, distance))
        if not near:
            self.approach_since = None
            return 0
        if self.approach_since is None:
            self.approach_since = now
        return near if approaching and now - self.approach_since >= 2 else 0


class ReturnWarnings:
    """Repeat while reliably outside, with a quiet interval after measurable return progress."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.history = deque()
        self.last_sample = None
        self.returning_until = 0
        self.next_warning = 0

    def pause(self):
        self.history.clear()
        self.last_sample = None

    def due(self, sample, distance, margin, confirmed, now):
        if distance is None:
            self.pause()
            return False
        if sample != self.last_sample:
            self.last_sample = sample
            while self.history and now - self.history[0][0] > 12:
                self.history.popleft()
            if self.history:
                initial = self.history[0][1]
                previous = self.history[-1][1]
                if initial - distance > max(5, margin / 2) and previous - distance > 1:
                    self.returning_until = now + 10
            self.history.append((now, distance))
        return confirmed and now >= max(self.next_warning, self.returning_until)

    def sent(self, now):
        self.next_warning = now + 6
