"""Native touchscreen dashboard for the USB LoRa base station."""

import argparse
from collections import deque
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from lora import LoraReceiver
from native_map import EARTH_CIRCUMFERENCE, TrackerMap, wrapped_delta


def usb_ports():
    from serial.tools import list_ports

    stable = {str(path.resolve()): str(path) for path in sorted(Path("/dev/serial/by-id").glob("*"))}
    return list(dict.fromkeys(stable.get(port.device, port.device)
                             for port in list_ports.comports() if port.vid == 0x303A))


def distance_meters(a, b):
    latitude = (b[0] - a[0]) / 360
    longitude = wrapped_delta(b[1] / 360, a[1] / 360)
    east = longitude * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(latitude, east) * EARTH_CIRCUMFERENCE


class Breadcrumbs:
    def __init__(self):
        self.enabled = True
        self.points = deque(maxlen=300)
        self.last_sample = None
        self.anchor = None

    def pause(self):
        if self.points and self.points[-1] is not None:
            self.points.append(None)
        self.anchor = None

    def add(self, packet, point):
        if packet["sample"] == self.last_sample:
            return
        self.last_sample = packet["sample"]
        if not self.enabled:
            return
        threshold = max(6, packet["hdop"] * 4, packet["horizontalErrorM"] * 2)
        if self.anchor is None or distance_meters(self.anchor, point) >= threshold:
            self.points.append(point)
            self.anchor = point


class Dashboard:
    def __init__(self, root, fullscreen):
        self.root = root
        self.receiver = None
        self.point = None
        self.breadcrumbs = Breadcrumbs()
        self.tablet = fullscreen
        root.title("Dog Tracker")
        root.geometry("800x480")
        root.minsize(520, 340)
        root.attributes("-fullscreen", fullscreen)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.set_fullscreen(False))
        root.bind("<F11>", lambda _: self.set_fullscreen(not self.tablet))

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TFrame", background="#f5f8f6")
        style.configure("TLabel", background="#f5f8f6", foreground="#16382d", font=("DejaVu Sans", 11))
        style.configure("Title.TLabel", font=("DejaVu Sans", 15, "bold"))
        style.configure("TButton", font=("DejaVu Sans", 11), padding=(9, 10))
        style.configure("Active.TButton", foreground="#0a422c", background="#bcdfcc")

        nav = ttk.Frame(root, padding=(8, 4))
        nav.pack(fill="x")
        ttk.Label(nav, text="Dog Tracker", style="Title.TLabel").pack(side="left", padx=(0, 8))
        self.map_button = ttk.Button(nav, text="Map", command=self.show_map)
        self.map_button.pack(side="left", padx=3)
        self.connection_button = ttk.Button(nav, text="Connection", command=self.show_connection)
        self.connection_button.pack(side="left", padx=3)
        ttk.Button(nav, text="Exit", command=self.close).pack(side="right")

        self.map_screen = ttk.Frame(root)
        self.connection_screen = ttk.Frame(root, padding=14)
        self.screen = None
        self.build_map_screen()
        self.build_connection_screen()
        self.show_map()
        root.after(150, self.tick)

    def set_fullscreen(self, enabled):
        self.tablet = enabled
        self.root.attributes("-fullscreen", enabled)

    def build_map_screen(self):
        self.metrics = tk.StringVar(value="Waiting for collar  ·  Sats —  ·  RSSI —  ·  SNR —")
        self.map_note = tk.StringVar(value="Offline grid")
        self.map = TrackerMap(self.map_screen, self.map_note.set)
        self.map.pack(expand=True, fill="both")
        ttk.Label(self.map_screen, textvariable=self.metrics, padding=(9, 3)).place(x=8, y=8)
        ttk.Label(self.map_screen, textvariable=self.map_note, padding=(5, 2), font=("DejaVu Sans", 8)).place(
            relx=1, x=-8, y=39, anchor="ne"
        )
        bottom = ttk.Frame(self.map_screen, padding=(5, 3))
        bottom.place(relx=0.5, rely=1, y=-8, anchor="s")
        self.center_button = ttk.Button(bottom, text="Center", command=self.map.center_on_collar, state="disabled")
        self.center_button.pack(side="left", padx=2)
        for name, amount in (("−", -1), ("+", 1)):
            ttk.Button(bottom, text=name, width=3, command=lambda change=amount: self.map.change_zoom(change)).pack(
                side="left", padx=2
            )
        self.trail_button = ttk.Button(bottom, text="Breadcrumbs on", command=self.toggle_trail, style="Active.TButton")
        self.trail_button.pack(side="left", padx=2)
        self.layer_button = ttk.Button(bottom, text="Show aerial", command=self.toggle_layer)
        self.layer_button.pack(side="left", padx=2)

    def build_connection_screen(self):
        screen = self.connection_screen
        ttk.Label(screen, text="USB base station", style="Title.TLabel").pack(anchor="w")
        self.port = tk.StringVar()
        self.ports = ttk.Combobox(screen, textvariable=self.port, font=("DejaVu Sans", 12))
        self.ports.pack(fill="x", pady=9)
        self.connection_status = tk.StringVar(value="Connect the paired base station by USB.")
        self.device_details = tk.StringVar()
        controls = ttk.Frame(screen)
        controls.pack(fill="x")
        for text, command in (("Refresh USB ports", self.refresh_ports), ("Connect", self.connect),
                              ("Disconnect", self.disconnect)):
            ttk.Button(controls, text=text, command=command).pack(side="left", padx=(0, 5))
        ttk.Label(screen, textvariable=self.connection_status, wraplength=480).pack(anchor="w", pady=(12, 6))
        ttk.Label(screen, textvariable=self.device_details, wraplength=480).pack(anchor="w")

    def show_map(self):
        self.show(self.map_screen)

    def show_connection(self):
        self.refresh_ports()
        self.show(self.connection_screen)

    def show(self, screen):
        if self.screen is not None:
            self.screen.pack_forget()
        self.screen = screen
        screen.pack(expand=True, fill="both")
        self.map_button.configure(style="Active.TButton" if screen is self.map_screen else "TButton")
        self.connection_button.configure(style="Active.TButton" if screen is self.connection_screen else "TButton")

    def refresh_ports(self):
        try:
            found = usb_ports()
        except ImportError:
            self.connection_status.set("Install python3-serial to read the USB base station.")
            found = []
        self.ports["values"] = found
        if len(found) == 1 and not self.port.get():
            self.port.set(found[0])
        return found

    def connect(self):
        path = self.port.get().strip()
        if not path:
            self.connection_status.set("Choose the base station’s serial device.")
            self.show_connection()
            return
        try:
            import serial  # noqa: F401
        except ImportError:
            self.connection_status.set("Install python3-serial to read the USB base station.")
            self.show_connection()
            return
        self.disconnect()
        self.point = None
        self.breadcrumbs.points.clear()
        self.breadcrumbs.last_sample = None
        self.map.follow = True
        self.map.set_collar(None, False, ())
        self.receiver = LoraReceiver(path).__enter__()
        self.connection_status.set("Waiting for LoRa packets from the collar.")

    def disconnect(self):
        if self.receiver is not None:
            self.receiver.__exit__(None, None, None)
            self.receiver = None
        self.breadcrumbs.pause()
        self.connection_status.set("Disconnected.")
        self.device_details.set("")

    def toggle_trail(self):
        trail = self.breadcrumbs
        trail.enabled = not trail.enabled
        trail.pause()
        self.trail_button.configure(text="Breadcrumbs on" if trail.enabled else "Breadcrumbs off",
                                    style="Active.TButton" if trail.enabled else "TButton")
        self.map.trail = trail.points if trail.enabled else ()
        self.map.redraw()

    def toggle_layer(self):
        try:
            self.map.set_mode("Aerial" if self.map.mode == "Grid" else "Grid")
        except ImportError:
            self.map_note.set("Install python3-pil.imagetk for aerial imagery")
            return
        self.layer_button.configure(text="Show grid" if self.map.mode == "Aerial" else "Show aerial")

    def tick(self):
        packet = self.receiver.status() if self.receiver else None
        if packet is not None:
            sats = packet["satellites"] if packet["satellites"] >= 0 else "—"
            fix = "GPS fix" if packet["trusted"] else "Acquiring GPS"
            self.metrics.set(f"{fix}  ·  Sats {sats}  ·  RSSI {packet['rssi']:.0f} dBm  ·  SNR {packet['snr']:.1f} dB")
            self.connection_status.set("LoRa connected through the USB base station.")
            battery = packet["batteryMv"]
            voltage = f"{battery / 1000:.2f} V" if battery else "Unavailable"
            self.device_details.set(f"Collar battery {voltage}\n{self.receiver.path}")
            if packet["trusted"]:
                self.point = packet["latitude"], packet["longitude"]
                self.breadcrumbs.add(packet, self.point)
            else:
                self.breadcrumbs.pause()
        else:
            state = "Last known position" if self.point else "Waiting for collar"
            self.metrics.set(f"{state}  ·  Sats —  ·  RSSI —  ·  SNR —")
            if self.receiver is not None:
                self.connection_status.set(self.receiver.error or "Waiting for LoRa packets from the collar.")
                self.device_details.set(self.receiver.path)
            self.breadcrumbs.pause()

        self.center_button.configure(state="normal" if self.point else "disabled")
        if self.screen is self.map_screen:
            self.map.set_collar(self.point, packet is not None and packet["trusted"],
                                self.breadcrumbs.points if self.breadcrumbs.enabled else ())
        self.root.after(350, self.tick)

    def close(self):
        self.disconnect()
        self.map.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", metavar="DEVICE", help="USB serial device of the base station")
    parser.add_argument("--windowed", action="store_true", help="Open in a window")
    options = parser.parse_args()
    root = tk.Tk()
    app = Dashboard(root, fullscreen=not options.windowed)
    if options.serial:
        app.port.set(options.serial)
        app.connect()
    elif len(app.refresh_ports()) == 1:
        app.connect()
    else:
        app.show_connection()
    root.mainloop()


if __name__ == "__main__":
    main()
