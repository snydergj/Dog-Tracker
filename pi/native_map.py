"""Tk map canvas with an offline grid and optional USGS imagery."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from io import BytesIO
import math
import sys
import time
import tkinter as tk
from urllib.request import urlopen


TILE_SIZE = 256
EARTH_CIRCUMFERENCE = 40075016.686
MAX_IMAGERY_ZOOM = 16
USGS_TILES = "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile"


def project(latitude, longitude):
    latitude = math.radians(max(-85.051129, min(85.051129, latitude)))
    return ((longitude + 180) / 360) % 1, (1 - math.asinh(math.tan(latitude)) / math.pi) / 2


def unproject(x, y):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * max(0, min(1, y)))))), (x % 1) * 360 - 180


def wrapped_delta(value, origin):
    return (value - origin + 0.5) % 1 - 0.5


def meters_per_pixel(world_y, zoom):
    latitude = math.atan(math.sinh(math.pi * (1 - 2 * world_y)))
    return EARTH_CIRCUMFERENCE * math.cos(latitude) / (TILE_SIZE << zoom)


def pinch_view(anchor, start_zoom, start_distance, first, second, width, height):
    distance = math.dist(first, second)
    zoom = max(2, min(20, start_zoom + round(math.log2(max(1, distance) / start_distance))))
    scale = TILE_SIZE << zoom
    midpoint = tuple((a + b) / 2 for a, b in zip(first, second))
    center = ((anchor[0] - (midpoint[0] - width / 2) / scale) % 1,
              max(0, min(1, anchor[1] - (midpoint[1] - height / 2) / scale)))
    return center, zoom


@lru_cache(maxsize=24)
def source_tile(zoom, x, y):
    from PIL import Image

    with urlopen(f"{USGS_TILES}/{zoom}/{y}/{x}", timeout=4) as response:
        data = response.read(1024 * 1024)
    with Image.open(BytesIO(data)) as tile:
        return tile.convert("RGB")


def read_tile(key):
    zoom, x, y = key
    source_zoom = min(zoom, MAX_IMAGERY_ZOOM)
    scale = 1 << (zoom - source_zoom)
    tile = source_tile(source_zoom, x // scale, y // scale)
    size = TILE_SIZE // scale
    left = (x % scale) * size
    top = (y % scale) * size
    return tile.crop((left, top, left + size, top + size)).resize((TILE_SIZE, TILE_SIZE))


class Imagery:
    def __init__(self, canvas, image_factory):
        self.canvas = canvas
        self.image_factory = image_factory
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="imagery")
        self.pending = {}
        self.cache = OrderedDict()

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def draw(self, key, x, y):
        entry = self.cache.get(key)
        if entry is not None:
            image, retry_at = entry
            if image is not None:
                self.cache.move_to_end(key)
                self.canvas.create_image(x, y, image=image, anchor="nw")
                return True
            if time.monotonic() < retry_at:
                return False
            del self.cache[key]
        if key not in self.pending and len(self.pending) < 8:
            self.pending[key] = self.executor.submit(read_tile, key)
        return False

    def collect(self):
        for key, work in list(self.pending.items()):
            if not work.done():
                continue
            del self.pending[key]
            try:
                self.cache[key] = self.image_factory(work.result(), master=self.canvas), 0
            except (ValueError, OSError, tk.TclError):
                self.cache[key] = None, time.monotonic() + 30
            while len(self.cache) > 60:
                self.cache.popitem(last=False)


class TrackerMap(tk.Canvas):
    def __init__(self, parent, on_view_change):
        super().__init__(parent, background="#141f29", highlightthickness=0)
        self.on_view_change = on_view_change
        self.center = project(39, -96)
        self.zoom = 4
        self.point = None
        self.fresh = False
        self.trail = ()
        self.drag = None
        self.follow = True
        self.mode = "Grid"
        self.imagery = None
        self.fence = None
        self.keep_out = None
        self.draft = None
        self.on_pick = None
        self.touch_input = None
        self.touches = {}
        self.pinch = None
        self.bind("<Configure>", lambda _: self.redraw())
        self.bind("<Unmap>", self.cancel_touch)
        self.bind("<ButtonPress-1>", lambda event: self.start_pan(event.x, event.y))
        self.bind("<B1-Motion>", lambda event: self.pan(event.x, event.y))
        self.bind("<ButtonRelease-1>", lambda event: self.pick(event.x, event.y))
        self.bind("<MouseWheel>", lambda event: self.change_zoom(1 if event.delta > 0 else -1))
        self.bind("<Button-4>", lambda _: self.change_zoom(1))
        self.bind("<Button-5>", lambda _: self.change_zoom(-1))
        if sys.platform.startswith("linux") and self.tk.call("tk", "windowingsystem") == "x11":
            self.touch_binding = self.bind("<Map>", self.enable_touch, add="+")

    def enable_touch(self, _event):
        from x11_touch import TouchInput

        self.unbind("<Map>", self.touch_binding)
        try:
            self.touch_input = TouchInput(self, self.handle_touch)
        except (AttributeError, OSError) as error:
            print(f"Map touch gestures unavailable: {error}", flush=True)

    def set_mode(self, mode):
        if mode == "Aerial" and self.imagery is None:
            from PIL.ImageTk import PhotoImage

            self.imagery = Imagery(self, PhotoImage)
        self.mode = mode
        self.redraw()

    def close(self):
        if self.touch_input:
            self.touch_input.close()
        if self.imagery:
            self.imagery.close()

    def cancel_touch(self, _event=None):
        self.touches.clear()
        self.pinch = self.drag = None

    def set_collar(self, point, fresh, trail):
        if point is not None:
            if self.point is None and self.follow:
                self.zoom = 17
            if self.follow and fresh:
                self.center = project(*point)
        self.point = point
        self.fresh = fresh
        self.trail = trail
        self.redraw()

    def center_on_collar(self):
        if self.point is None:
            return
        self.follow = True
        self.center = project(*self.point)
        self.zoom = max(16, self.zoom)
        self.redraw()

    def change_zoom(self, amount):
        self.zoom = max(2, min(20, self.zoom + amount))
        self.redraw()

    def start_pan(self, x, y):
        self.drag = x, y, self.center

    def pan(self, x, y):
        if self.drag is None:
            return
        last_x, last_y, center = self.drag
        if math.hypot(x - last_x, y - last_y) < 5:
            return
        scale = TILE_SIZE << self.zoom
        self.center = (center[0] - (x - last_x) / scale) % 1, max(
            0, min(1, center[1] - (y - last_y) / scale)
        )
        self.follow = False
        self.redraw()

    def world_at(self, x, y):
        scale = TILE_SIZE << self.zoom
        return self.center[0] + (x - self.winfo_width() / 2) / scale, self.center[1] + (y - self.winfo_height() / 2) / scale

    def pick(self, x, y):
        drag, self.drag = self.drag, None
        if drag is None or self.on_pick is None or math.hypot(x - drag[0], y - drag[1]) >= 5:
            return
        self.on_pick(unproject(*self.world_at(x, y)))

    def handle_touch(self, event, identifier, x, y):
        if event == "begin":
            self.touches[identifier] = (x, y)
            if len(self.touches) == 1:
                self.start_pan(x, y)
            elif len(self.touches) == 2:
                first, second = self.touches.values()
                midpoint = tuple((a + b) / 2 for a, b in zip(first, second))
                self.pinch = (self.world_at(*midpoint), self.zoom, max(1, math.dist(first, second)))
                self.drag = None
                self.follow = False
        elif identifier in self.touches and event == "update":
            self.touches[identifier] = (x, y)
            if self.pinch and len(self.touches) == 2:
                self.center, self.zoom = pinch_view(*self.pinch, *self.touches.values(),
                                                    self.winfo_width(), self.winfo_height())
                self.redraw()
            elif self.pinch is None and len(self.touches) == 1:
                self.pan(x, y)
        elif identifier in self.touches and event == "end":
            del self.touches[identifier]
            if not self.touches:
                if self.pinch is None:
                    self.pick(x, y)
                self.pinch = None
                self.drag = None

    def redraw(self):
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 2:
            return
        self.delete("all")
        scale = TILE_SIZE << self.zoom
        center_x, center_y = self.center
        left, top = center_x * scale - width / 2, center_y * scale - height / 2
        for x in range(-round(left) % 48, width, 48):
            self.create_line(x, 0, x, height, fill="#263743")
        for y in range(-round(top) % 48, height, 48):
            self.create_line(0, y, width, y, fill="#263743")

        note = "Offline grid"
        if self.mode == "Aerial":
            self.imagery.collect()
            visible = 0
            tiles = 1 << self.zoom
            for y in range(max(0, math.floor(top / TILE_SIZE)), min(tiles, math.ceil((top + height) / TILE_SIZE))):
                for x in range(math.floor(left / TILE_SIZE), math.ceil((left + width) / TILE_SIZE)):
                    visible += self.imagery.draw((self.zoom, x % tiles, y), x * TILE_SIZE - left, y * TILE_SIZE - top)
            note = "Imagery · USGS National Geospatial Program" if visible else "Aerial imagery unavailable or loading"
        self.on_view_change(note)

        def screen(point):
            x, y = project(*point)
            return width / 2 + wrapped_delta(x, center_x) * scale, y * scale - top

        fences = (self.fence, self.keep_out, self.draft)
        for fence in fences:
            if fence is None:
                continue
            draft = fence is self.draft
            color = "#f5a778" if fence["mode"] == "outside" else "#a8fac3" if draft else "#78d99e"
            if fence.get("shape") == "circle" and fence.get("center") is not None:
                x, y = screen(fence["center"])
                radius = fence["radiusFeet"] * 0.3048 / meters_per_pixel(project(*fence["center"])[1], self.zoom)
                self.create_oval(x - radius, y - radius, x + radius, y + radius, outline=color, width=3)
                if draft:
                    self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="")
            elif fence.get("points"):
                corners = [screen(point) for point in fence["points"]]
                if len(corners) >= 3:
                    self.create_polygon(*corners, fill="", outline=color, width=3)
                elif len(corners) == 2:
                    self.create_line(*corners, fill=color, width=3)
                if draft:
                    for x, y in corners:
                        self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="")

        previous = None
        for point in self.trail:
            current = screen(point) if point else None
            if previous and current and abs(current[0] - previous[0]) < scale / 2:
                self.create_line(*previous, *current, width=4, fill="#1676d2", capstyle="round")
            previous = current
        if self.point:
            x, y = screen(self.point)
            self.create_oval(x - 8, y - 8, x + 8, y + 8, fill="#1676d2" if self.fresh else "#9a651d",
                             outline="white", width=3)

        resolution = meters_per_pixel(center_y, self.zoom)
        feet = 80 * resolution / 0.3048
        order = 10 ** math.floor(math.log10(feet))
        rounded = min((order, 2 * order, 5 * order, 10 * order), key=lambda value: abs(value - feet))
        bar_width = rounded * 0.3048 / resolution
        self.create_rectangle(8, height - 33, 24 + bar_width, height - 8, fill="#182535", outline="")
        self.create_text(16, height - 26, anchor="w", text=f"{rounded:g} ft", fill="#dce8f0")
        self.create_line(16, height - 14, 16 + bar_width, height - 14, fill="#dce8f0", width=2)
