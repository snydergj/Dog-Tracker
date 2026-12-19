"""Native touchscreen dashboard for the USB LoRa base station."""

import argparse
from collections import deque
import math
from pathlib import Path
import shutil
import struct
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk

from geofence import (
    MAX_FENCE_ERROR_M, FenceMonitor, ReturnWarnings, load_base_point, load_presets,
    save_base_point, save_presets, validate,
)
from lora import LoraReceiver, NOTICE_SECONDS
from native_map import EARTH_CIRCUMFERENCE, TrackerMap, wrapped_delta
from phone import PhoneView
from telemetry import TelemetryStrip
from keyboard import edit_text
from geofence import FENCE_PATH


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


def play_alert(player, level):
    rate = 8000
    frequency = 900 if level == 4 else 650
    samples = b"".join(struct.pack("<h", int(1000 * math.sin(2 * math.pi * frequency * index / rate)))
                       for index in range(1440))
    if level == 4:
        samples += b"\0" * 960 + samples
    try:
        subprocess.run([player, "-q", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", "1"],
                       input=samples, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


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

    def clear(self):
        self.points.clear()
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
        self.fence_monitor = FenceMonitor()
        self.keep_out_monitor = FenceMonitor()
        self.return_warnings = ReturnWarnings()
        try:
            self.base_point = load_base_point()
        except (OSError, ValueError):
            self.base_point = None
        self.presets, self.active_fence, self.active_keep_out = [], -1, -1
        self.fence_load_error = None
        try:
            self.presets, self.active_fence, self.active_keep_out = load_presets()
        except (OSError, ValueError) as error:
            self.fence_load_error = f"Could not read fences: {error}"
        self.alerts_enabled = False
        self.collar_alerts_enabled = True
        self.audio_player = shutil.which("aplay")
        self.drawing = None
        self.picker = None
        self.fence_message = tk.StringVar(value=self.fence_load_error or "")
        self.phone = None
        self.phone_qr = None
        self.phone_state = {}
        self.fence_sync_status = tk.StringVar(value="Send fences to the collar for offline use.")
        self.command_message = tk.StringVar()
        self.local_notice_until = 0
        self.phone_link = tk.StringVar(value="Start phone sharing to get a link and QR code.")
        self.phone_note = tk.StringVar()
        self.tablet = fullscreen
        self.blanker = tk.Frame(root, background="black", cursor="none", takefocus=True)
        self.blanker.bind("<ButtonRelease-1>", self.wake_screen)
        self.blanker.bind("<KeyPress>", self.wake_screen)
        self.screen_focus = None
        root.title("Jamboni")
        self.name_path = FENCE_PATH.with_name("collar-name.txt")
        try:
            saved_name = self.name_path.read_text(encoding="utf-8").strip()[:24]
        except OSError:
            saved_name = ""
        self.collar_name = tk.StringVar(value=saved_name or "Collar")
        root.geometry("800x480")
        root.minsize(520, 340)
        root.attributes("-fullscreen", fullscreen)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", self.go_back)
        root.bind("<F11>", lambda _: self.set_fullscreen(not self.tablet))

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TFrame", background="#111c27")
        style.configure("TLabel", background="#111c27", foreground="#dfebf6", font=("DejaVu Sans", 11))
        style.configure("Title.TLabel", font=("DejaVu Sans", 15, "bold"))
        style.configure("TButton", font=("DejaVu Sans", 11), padding=(8, 9), background="#23374a",
                        foreground="#e7f2fb", bordercolor="#354f64", lightcolor="#23374a", darkcolor="#23374a")
        style.map("TButton", background=[("active", "#324f68"), ("disabled", "#1a2a38")],
                  foreground=[("disabled", "#7f98ad")])
        style.configure("Active.TButton", foreground="#b8f5d9", background="#254839")
        style.configure("TEntry", foreground="#eef6fc", fieldbackground="#182b3d", insertcolor="#eef6fc")
        style.configure("TCombobox", foreground="#eef6fc", fieldbackground="#182b3d", background="#29455d")
        style.map("TCombobox", fieldbackground=[("readonly", "#182b3d")], foreground=[("readonly", "#eef6fc")])

        nav = ttk.Frame(root, padding=(8, 4))
        nav.pack(fill="x")
        ttk.Button(nav, textvariable=self.collar_name, width=9, command=self.rename_collar).pack(side="left", padx=(0, 8))
        self.map_button = ttk.Button(nav, text="Map", width=-5, command=self.show_map)
        self.map_button.pack(side="left", padx=3)
        self.connection_button = ttk.Button(nav, text="Connection", width=-10, command=self.show_connection)
        self.connection_button.pack(side="left", padx=3)
        ttk.Button(nav, text="Fences", width=-6, command=self.toggle_fence_editor).pack(side="left", padx=3)
        ttk.Button(nav, text="Exit", width=-5, command=self.close).pack(side="right")
        ttk.Button(nav, text="Blank", width=-5, command=self.blank_screen).pack(side="right", padx=3)
        self.telemetry = TelemetryStrip(nav, root)
        self.telemetry.pack(side="left", expand=True, fill="x", padx=3)

        self.map_screen = ttk.Frame(root)
        self.connection_screen = ttk.Frame(root, padding=14)
        self.screen = None
        self.build_map_screen()
        self.build_fence_editor()
        self.build_connection_screen()
        self.map.fence = self.selected_fence()
        self.map.keep_out = self.selected_keep_out()
        self.show_map()
        self.tick_job = root.after(150, self.tick)

    def set_fullscreen(self, enabled):
        self.tablet = enabled
        self.root.attributes("-fullscreen", enabled)

    def rename_collar(self):
        def save_name(text):
            name = text.strip()
            if not name or len(name) > 24:
                return False
            try:
                self.name_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.name_path.with_suffix(".tmp")
                temporary.write_text(name, encoding="utf-8")
                temporary.replace(self.name_path)
            except OSError as error:
                self.command_message.set(f"Could not save collar name: {error}")
                self.local_notice_until = time.monotonic() + NOTICE_SECONDS
                return False
            return True
        edit_text(self.root, "Collar name (1–24 characters)", self.collar_name, on_save=save_name)

    def blank_screen(self):
        self.screen_focus = self.root.focus_get()
        if not self.tablet:
            self.root.attributes("-fullscreen", True)
        self.blanker.place(x=0, y=0, relwidth=1, relheight=1)
        self.blanker.lift()
        self.blanker.focus_set()

    def wake_screen(self, _event):
        self.blanker.place_forget()
        if not self.tablet:
            self.root.attributes("-fullscreen", False)
        if self.screen_focus is not None and self.screen_focus.winfo_exists():
            self.screen_focus.focus_set()
        self.screen_focus = None
        return "break"

    def go_back(self, _event):
        if self.telemetry.dismiss():
            return
        if self.phone_qr is not None:
            self.close_phone_qr()
        elif self.picker is not None:
            self.close_picker()
        elif self.screen in (self.connection_screen, self.fence_screen):
            self.show_map()
        else:
            self.set_fullscreen(False)

    def build_map_screen(self):
        self.metrics = tk.StringVar(value="Waiting for collar  ·  Sats —  ·  RSSI —  ·  SNR —")
        self.map_note = tk.StringVar(value="Offline grid")
        self.map = TrackerMap(self.map_screen, self.map_note.set)
        status = ttk.Frame(self.map_screen)
        status.place(x=8, y=8)
        self.fence_notice = ttk.Label(status, textvariable=self.fence_message, padding=(8, 4), wraplength=440)
        command_notice = ttk.Label(status, textvariable=self.command_message, padding=(8, 4), wraplength=440)
        for row, (label, value) in enumerate(((self.fence_notice, self.fence_message),
                                              (command_notice, self.command_message))):
            label.grid(row=row, sticky="w")
            self.hide_empty_status(label, value)
            value.trace_add("write", lambda *_, widget=label, text=value: self.hide_empty_status(widget, text))
        ttk.Label(self.map_screen, textvariable=self.map_note, padding=(5, 2), font=("DejaVu Sans", 8)).place(
            relx=1, x=-8, y=39, anchor="ne"
        )
        toolbar = ttk.Frame(self.map_screen, height=44)
        toolbar.pack(side="bottom", fill="x")
        self.map.pack(expand=True, fill="both")
        self.center_button = ttk.Button(toolbar, text="Center", width=6, command=self.map.center_on_collar, state="disabled")
        self.trail_button = ttk.Button(toolbar, text="Trail on", width=8, command=self.toggle_trail, style="Active.TButton")
        self.layer_button = ttk.Button(toolbar, text="Satellite", width=9, command=self.toggle_layer)
        self.map_tools = (
            self.center_button,
            ttk.Button(toolbar, text="−", width=3, command=lambda: self.map.change_zoom(-1)),
            ttk.Button(toolbar, text="+", width=3, command=lambda: self.map.change_zoom(1)),
            self.trail_button,
            ttk.Button(toolbar, text="Clear trail", width=9, command=self.clear_trail),
            self.layer_button,
            ttk.Button(toolbar, text="Fence", width=5, command=self.toggle_fence_editor),
            ttk.Button(toolbar, text="Beep", width=5, command=lambda: self.send_signal("beep")),
            ttk.Button(toolbar, text="Vibrate", width=7, command=lambda: self.send_signal("vibrate")),
        )
        toolbar.bind("<Configure>", lambda event: self.layout_map_tools(toolbar, event.width))
        self.drawing_tools = ttk.Frame(self.map_screen, padding=4)
        for label, action in (("Undo last point", self.undo_point),
                              ("Name / Save", self.toggle_fence_editor),
                              ("Discard drawing", self.confirm_discard_drawing)):
            ttk.Button(self.drawing_tools, text=label, command=action).pack(side="left", padx=3)

    @staticmethod
    def hide_empty_status(label, text):
        if not text.get():
            label.grid_remove()
        elif not label.winfo_manager():
            label.grid()

    def layout_map_tools(self, toolbar, width):
        if width < 20:
            return
        rows = [[]]
        used = 0
        for button in self.map_tools:
            needed = button.winfo_reqwidth() + 4
            if rows[-1] and used + needed > width - 8:
                rows.append([])
                used = 0
            rows[-1].append(button)
            used += needed
        # Place buttons in their own parent. Packing into sibling rows can obscure
        # the controls on the Pi even when Tk reports them as mapped.
        top = 3
        for row in rows:
            height = max(button.winfo_reqheight() for button in row)
            row_width = sum(button.winfo_reqwidth() + 4 for button in row)
            x = max(4, (width - row_width) // 2)
            for button in row:
                button_width = button.winfo_reqwidth()
                button.place(x=x + 2, y=top, width=button_width, height=height, bordermode="ignore")
                x += button_width + 4
            top += height + 4
        if int(toolbar.cget("height")) != top:
            toolbar.configure(height=top)

    def build_fence_editor(self):
        ttk.Style(self.root).configure("Fence.TButton", padding=(8, 4))
        self.fence_screen = ttk.Frame(self.root)
        self.fence_panel = panel = ttk.Frame(self.fence_screen, padding=8)
        panel.pack(expand=True)
        ttk.Button(self.fence_screen, text="Back to map", command=self.leave_fence_editor).pack(side="bottom", fill="x")
        ttk.Label(self.fence_screen, textvariable=self.fence_message, wraplength=700).pack(side="bottom", fill="x")
        self.fence_choice = ttk.Button(panel, style="Fence.TButton", width=21, command=lambda: self.show_fence_picker(False))
        self.fence_choice.grid(row=0, column=0, columnspan=2, sticky="ew", pady=3)
        self.keep_out_choice = ttk.Button(panel, style="Fence.TButton", width=21, command=lambda: self.show_fence_picker(True))
        self.keep_out_choice.grid(row=1, column=0, columnspan=2, sticky="ew", pady=3)
        self.fence_name = tk.StringVar()
        self.fence_radius = tk.StringVar(value="100")
        self.keep_out = tk.BooleanVar(value=False)
        fields = (("Name", ttk.Entry(panel, textvariable=self.fence_name, width=14)),
                  ("Radius (ft)", ttk.Entry(panel, textvariable=self.fence_radius, width=14)))
        for row, (label, field) in enumerate(fields, 2):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w")
            field.grid(row=row, column=1, sticky="ew", pady=3)
            variable = self.fence_name if row == 2 else self.fence_radius
            field.bind("<ButtonRelease-1>", lambda event, title=label, value=variable, number=row == 3:
                       edit_text(self.root, title, value, numeric=number))
        self.rule_button = ttk.Button(panel, style="Fence.TButton", text="Stay inside", command=self.toggle_rule)
        self.rule_button.grid(row=4, column=0, sticky="ew", padx=2, pady=2)
        ttk.Button(panel, style="Fence.TButton", text="New", command=self.new_fence).grid(row=4, column=1, sticky="ew", padx=2, pady=2)
        buttons = (("Polygon", lambda: self.start_drawing("polygon")), ("Circle", lambda: self.start_drawing("circle")),
                   ("Undo point", self.undo_point), ("Save", self.save_fence), ("Cancel edit", self.cancel_edit),
                   ("Alerts off", self.toggle_alerts))
        for index, (label, action) in enumerate(buttons):
            button = ttk.Button(panel, style="Fence.TButton", text=label, command=action)
            button.grid(row=5 + index // 2, column=index % 2, sticky="ew", padx=2, pady=2)
            if label == "Alerts off":
                self.alert_button = button
        self.collar_alert_button = ttk.Button(panel, style="Fence.TButton", text="Collar beeps on", command=self.toggle_collar_alerts)
        self.collar_alert_button.grid(row=8, column=0, sticky="ew", padx=2, pady=2)
        ttk.Button(panel, style="Fence.TButton", text="Delete saved fence", command=self.delete_fence_picker).grid(
            row=8, column=1, sticky="ew", padx=2, pady=2)
        ttk.Button(panel, style="Fence.TButton", text="Update collar", command=self.sync_collar_fences).grid(
            row=9, column=0, sticky="ew", padx=2, pady=2)
        ttk.Label(panel, textvariable=self.fence_sync_status, wraplength=240).grid(row=9, column=1, sticky="w")
        self.refresh_fence_choice()
        self.fence_radius.trace_add("write", lambda *_: self.update_draft())

    def selected_fence(self):
        return self.presets[self.active_fence] if self.active_fence >= 0 else None

    def selected_keep_out(self):
        return self.presets[self.active_keep_out] if self.active_keep_out >= 0 else None

    def refresh_fence_choice(self):
        main, zone = self.selected_fence(), self.selected_keep_out()
        self.fence_choice.configure(text=f"Main: {main['name']}" if main else "Main fence off")
        self.keep_out_choice.configure(text=f"Keep out: {zone['name']}" if zone else "Extra keep-out off")
        self.show_saved_rule()

    def show_fence_picker(self, extra):
        title = "Extra keep-out zone" if extra else "Main fence"
        indices = [-1, *[index for index, fence in enumerate(self.presets)
                        if not extra or (index != self.active_fence and fence["mode"] == "outside")]]
        selected = self.active_keep_out if extra else self.active_fence
        choices = [(index, "Off" if index < 0 else self.presets[index]["name"]) for index in indices]
        self.show_picker(title, choices, selected, lambda value: self.choose_fence(value, extra))

    def show_picker(self, title, choices, selected, on_choose):
        self.close_picker()
        self.close_phone_qr()
        panel = self.picker = ttk.Frame(self.root, padding=8, relief="raised")
        panel.place(relx=0.5, rely=0.52, anchor="center")
        ttk.Label(panel, text=title, style="Title.TLabel").pack(anchor="w")
        for value, label in choices:
            style = "Active.TButton" if value == selected else "TButton"
            ttk.Button(panel, text=label, style=style, width=28,
                       command=lambda choice=value: on_choose(choice)).pack(fill="x", pady=1)
        ttk.Button(panel, text="Close", command=self.close_picker).pack(fill="x", pady=(4, 0))

    def close_picker(self):
        if self.picker is not None:
            self.picker.destroy()
            self.picker = None

    def choose_fence(self, index, extra):
        self.close_picker()
        if extra:
            self.persist_fences(self.presets, self.active_fence, index)
        else:
            self.persist_fences(self.presets, index)

    def toggle_fence_editor(self):
        if self.screen is self.fence_screen:
            self.leave_fence_editor()
        else:
            if self.drawing is None:
                self.show_saved_rule()
            self.show(self.fence_screen)

    def leave_fence_editor(self):
        if self.drawing is not None:
            self.confirm_leave_drawing(self.show_map)
        else:
            self.show_map()

    def delete_fence_picker(self):
        self.show_picker("Delete saved fence", [(i, fence["name"]) for i, fence in enumerate(self.presets)],
                         None, self.confirm_delete_fence)

    def confirm_delete_fence(self, index):
        self.show_picker(f"Delete {self.presets[index]['name']}?", [(index, "Delete fence")],
                         None, self.delete_fence)

    def delete_fence(self, index):
        self.close_picker()
        def remap(active):
            return -1 if active == index else active - (active > index)
        self.persist_fences([f for i, f in enumerate(self.presets) if i != index],
                            remap(self.active_fence), remap(self.active_keep_out))

    def persist_fences(self, presets, active, keep_out=None):
        if keep_out is None:
            keep_out = self.active_keep_out
        if keep_out >= 0 and (keep_out == active or presets[keep_out]["mode"] != "outside"):
            keep_out = -1
        try:
            save_presets(presets, active, keep_out=keep_out)
        except OSError as error:
            self.fence_message.set(f"Could not save fence: {error}")
            self.refresh_fence_choice()
            return False
        self.presets, self.active_fence, self.active_keep_out = presets, active, keep_out
        self.map.fence = self.selected_fence()
        self.map.keep_out = self.selected_keep_out()
        self.fence_monitor.reset()
        self.keep_out_monitor.reset()
        self.return_warnings.reset()
        self.refresh_fence_choice()
        self.cancel_edit()
        self.prompt_collar_sync()
        return True

    def prompt_collar_sync(self):
        self.fence_sync_status.set("Changes saved on Pi · collar update pending")
        if self.receiver:
            self.receiver.sync_status = self.fence_sync_status.get()
        self.root.after_idle(lambda: self.show_picker(
            "Update the collar with these fences?", [("send", "Send over LoRa now")], None,
            lambda _: self.sync_collar_fences()))

    def sync_collar_fences(self):
        self.close_picker()
        fences = [f for f in (self.selected_fence(), self.selected_keep_out()) if f is not None]
        if not self.receiver:
            self.fence_sync_status.set("Connect the USB base before sending fences.")
        else:
            self.receiver.sync_fences(fences, self.base_point, self.collar_alerts_enabled)
            self.fence_sync_status.set(self.receiver.sync_status)

    def show_saved_rule(self):
        fence = self.selected_fence()
        self.set_rule(fence is not None and fence["mode"] == "outside")

    def set_rule(self, keep_out):
        self.keep_out.set(keep_out)
        self.rule_button.configure(text="Keep out" if keep_out else "Stay inside")

    def toggle_rule(self):
        self.set_rule(not self.keep_out.get())
        if self.drawing is None and self.selected_fence() is not None:
            self.fence_message.set("Tap Save to apply the rule to this fence")

    def start_drawing(self, shape):
        if self.drawing is not None and self.drawing["points"]:
            self.confirm_leave_drawing(lambda: self.start_drawing(shape))
            return
        self.drawing = {"shape": shape, "points": []}
        self.map.follow = False
        self.map.on_pick = self.add_point
        self.fence_message.set("Tap the map to place the center" if shape == "circle" else "Tap the map to set the corners")
        self.update_draft()
        self.show_map()
        self.drawing_tools.place(relx=.5, rely=1, y=-100, anchor="s")
        self.drawing_tools.lift()

    def confirm_leave_drawing(self, action):
        def choose(choice):
            self.close_picker()
            if choice == "save":
                self.save_fence()
                if self.drawing is None:
                    action()
                else:
                    self.show(self.fence_screen)
            elif choice == "discard":
                self.cancel_edit()
                action()
        self.show_picker("Save this fence before leaving?",
                         [("save", "Save fence"), ("discard", "Discard changes")], None, choose)

    def confirm_discard_drawing(self):
        self.confirm_leave_drawing(self.show_map)

    def new_fence(self):
        if self.drawing is not None and self.drawing["points"]:
            self.confirm_leave_drawing(self.new_fence)
            return
        self.fence_name.set("")
        self.fence_radius.set("100")
        self.set_rule(False)
        self.start_drawing("polygon")

    def add_point(self, point):
        points = self.drawing["points"]
        if self.drawing["shape"] == "circle":
            points[:] = [point]
        elif len(points) < 40:
            points.append(point)
        self.update_draft()
        self.fence_message.set(f"{len(points)} points · Undo last point to correct the latest corner · Name / Save when finished")

    def undo_point(self):
        if self.drawing and self.drawing["points"]:
            self.drawing["points"].pop()
            self.update_draft()

    def draft_fence(self):
        if self.drawing is None:
            return None
        points = self.drawing["points"]
        fence = {"shape": self.drawing["shape"], "name": self.fence_name.get().strip(),
                 "mode": "outside" if self.keep_out.get() else "inside"}
        if fence["shape"] == "circle":
            try:
                radius = float(self.fence_radius.get())
            except ValueError:
                radius = 0
            fence.update(center=points[0] if points else None, radiusFeet=radius)
        else:
            fence["points"] = points[:]
        return fence

    def update_draft(self):
        self.map.draft = self.draft_fence()
        if self.map.draft and self.map.draft["shape"] == "circle" and not 1 <= self.map.draft["radiusFeet"] <= 100000:
            self.map.draft = None
        self.map.redraw()

    def save_fence(self):
        fence = self.draft_fence()
        if fence is None:
            saved = self.selected_fence()
            if saved is None:
                self.fence_message.set("Draw or select a fence to save")
                return
            presets = self.presets[:]
            presets[self.active_fence] = dict(saved, mode="outside" if self.keep_out.get() else "inside")
            if self.persist_fences(presets, self.active_fence):
                self.show_map()
            return
        if not validate(fence):
            self.fence_message.set("Enter a name and draw a valid polygon or circle")
            return
        presets = self.presets[:]
        index = next((i for i, item in enumerate(presets) if item["name"].casefold() == fence["name"].casefold()),
                     len(presets))
        if index == len(presets) and len(presets) >= 6:
            self.fence_message.set("Six presets saved. Use an existing name to replace one.")
            return
        presets[index:index + 1] = [fence]
        main = self.selected_fence()
        add_zone = fence["mode"] == "outside" and main is not None and main["mode"] == "inside" and index != self.active_fence
        if self.persist_fences(presets, self.active_fence if add_zone else index, index if add_zone else None):
            self.show_map()

    def cancel_edit(self):
        self.drawing = self.map.draft = self.map.on_pick = None
        self.drawing_tools.place_forget()
        self.show_saved_rule()
        self.fence_notice.configure(foreground="#dfebf6")
        fence = self.selected_fence() or self.selected_keep_out()
        self.fence_message.set(fence["name"] if fence else "")
        self.map.redraw()

    def toggle_alerts(self):
        self.alerts_enabled = not self.alerts_enabled
        self.fence_monitor.reset()
        self.keep_out_monitor.reset()
        self.alert_button.configure(text="Alerts on" if self.alerts_enabled else "Alerts off")

    def send_signal(self, action):
        if self.receiver is None or not self.receiver.signal(action):
            self.command_message.set("Collar command unavailable · check Connection")
            self.local_notice_until = time.monotonic() + NOTICE_SECONDS
        else:
            self.local_notice_until = 0
            self.command_message.set("Waiting for collar confirmation")

    def toggle_collar_alerts(self):
        self.collar_alerts_enabled = not self.collar_alerts_enabled
        self.return_warnings.reset()
        self.collar_alert_button.configure(text="Collar beeps on" if self.collar_alerts_enabled else "Collar beeps off")
        self.prompt_collar_sync()

    def build_connection_screen(self):
        screen = self.connection_screen
        ttk.Label(screen, text="USB base station", style="Title.TLabel").pack(anchor="w")
        self.port = tk.StringVar()
        ttk.Entry(screen, textvariable=self.port, font=("DejaVu Sans", 12)).pack(fill="x", pady=9)
        self.connection_status = tk.StringVar(value="Connect the paired base station by USB.")
        self.device_details = tk.StringVar()
        controls = ttk.Frame(screen)
        controls.pack(fill="x")
        for text, command in (("Choose USB port", self.show_usb_picker), ("Connect", self.connect),
                              ("Disconnect", self.disconnect)):
            ttk.Button(controls, text=text, command=command).pack(side="left", padx=(0, 5))
        ttk.Label(screen, textvariable=self.connection_status, wraplength=480).pack(anchor="w", pady=(12, 6))
        ttk.Label(screen, textvariable=self.device_details, wraplength=480).pack(anchor="w")
        recall = ttk.Frame(screen)
        recall.pack(fill="x", pady=(6, 0))
        ttk.Button(recall, text="Mark base here", command=self.mark_base_here).pack(side="left", padx=(0, 8))
        self.base_note = tk.StringVar(value="Base location saved." if self.base_point else "Place the collar beside the base, then mark it.")
        ttk.Label(recall, textvariable=self.base_note, wraplength=320).pack(side="left", fill="x", expand=True)
        ttk.Label(screen, text="Phone screen", style="Title.TLabel").pack(anchor="w", pady=(10, 4))
        link = ttk.Entry(screen, textvariable=self.phone_link, state="readonly")
        link.pack(fill="x")
        phone_controls = ttk.Frame(screen)
        phone_controls.pack(anchor="w", pady=4)
        self.share_button = ttk.Button(phone_controls, text="Start phone sharing", command=self.toggle_phone, width=18)
        self.qr_button = ttk.Button(phone_controls, text="Show QR", command=self.show_phone_qr, width=8, state="disabled")
        self.copy_button = ttk.Button(phone_controls, text="Copy link", command=self.copy_phone_link, width=8, state="disabled")
        for button in (self.share_button, self.qr_button, self.copy_button):
            button.pack(side="left", padx=(0, 5))
        ttk.Label(screen, textvariable=self.phone_note, wraplength=450).pack(anchor="w")

    def mark_base_here(self):
        packet = self.receiver.status() if self.receiver else None
        if not packet or not packet["trusted"] or packet["accuracyPending"]:
            self.base_note.set("Wait for a reliable collar GPS fix.")
            return
        point = (packet["latitude"], packet["longitude"])
        try:
            save_base_point(point)
        except OSError as error:
            self.base_note.set(f"Could not save base location: {error}")
            return
        self.base_point = point
        self.return_warnings.reset()
        self.base_note.set("Base location saved.")
        self.prompt_collar_sync()

    def show_usb_picker(self):
        ports = self.refresh_ports()
        if not ports:
            self.connection_status.set("No Heltec USB port found. Check the data cable and try again.")
            return
        self.show_picker("USB base station", [(port, Path(port).name) for port in ports], self.port.get(),
                         self.choose_usb_port)

    def choose_usb_port(self, port):
        self.port.set(port)
        self.close_picker()

    def copy_phone_link(self):
        if self.phone:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.phone.address)

    def start_phone(self, host):
        self.phone_note.set("")
        try:
            self.phone = PhoneView(host, lambda: self.phone_state, self.phone_signal)
        except (OSError, ValueError) as error:
            self.phone_link.set(f"Phone screen unavailable: {error}")
        else:
            self.phone_link.set(self.phone.address)
            self.share_button.configure(text="Stop phone sharing")
            self.qr_button.configure(state="normal")
            self.copy_button.configure(state="normal")
            print(f"Phone screen at {self.phone.address}", flush=True)

    def toggle_phone(self):
        if self.phone is None:
            self.start_phone("auto")
            return
        self.close_phone_qr()
        self.phone.close()
        self.phone = None
        self.phone_link.set("Phone sharing is off.")
        self.phone_note.set("")
        self.share_button.configure(text="Start phone sharing")
        self.qr_button.configure(state="disabled")
        self.copy_button.configure(state="disabled")

    def close_phone_qr(self, _event=None):
        if self.phone_qr is not None:
            self.phone_qr.destroy()
            self.phone_qr = None
        return "break"

    def show_phone_qr(self):
        if self.phone is None:
            return
        if self.phone_qr is not None:
            self.phone_qr.lift()
            return
        try:
            from qrcode import QRCode
        except ImportError:
            self.phone_note.set("Install python3-qrcode for the QR code, or use Copy link.")
            return
        self.phone_note.set("")
        qr = QRCode(border=4)
        qr.add_data(self.phone.address)
        matrix = qr.get_matrix()
        pixels = max(3, min(6, (self.root.winfo_height() - 120) // len(matrix)))
        size = len(matrix) * pixels
        self.close_picker()
        panel = self.phone_qr = ttk.Frame(self.root, padding=10, relief="raised")
        panel.place(relx=0.5, rely=0.54, anchor="center")
        ttk.Label(panel, text="Scan with your camera on the same Wi-Fi.", wraplength=size).pack(pady=(0, 8))
        canvas = tk.Canvas(panel, width=size, height=size, background="white", highlightthickness=0)
        for y, line in enumerate(matrix):
            for x, dark in enumerate(line):
                if dark:
                    canvas.create_rectangle(x * pixels, y * pixels, (x + 1) * pixels, (y + 1) * pixels,
                                            fill="black", outline="")
        canvas.pack()
        ttk.Button(panel, text="Close", command=self.close_phone_qr).pack(pady=(8, 0))

    def phone_signal(self, action):
        receiver = self.receiver
        return receiver is not None and receiver.signal(action)

    def show_map(self):
        self.show(self.map_screen)

    def show_connection(self):
        if self.drawing is not None:
            self.confirm_leave_drawing(self.show_connection)
            return
        self.refresh_ports()
        self.show(self.connection_screen)

    def show(self, screen):
        self.telemetry.dismiss()
        self.close_picker()
        self.close_phone_qr()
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
        self.breadcrumbs.clear()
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
        self.trail_button.configure(text="Trail on" if trail.enabled else "Trail off",
                                    style="Active.TButton" if trail.enabled else "TButton")
        self.map.trail = trail.points if trail.enabled else ()
        self.map.redraw()

    def clear_trail(self):
        self.breadcrumbs.clear()
        self.map.trail = ()
        self.map.redraw()

    def toggle_layer(self):
        try:
            self.map.set_mode("Aerial" if self.map.mode == "Grid" else "Grid")
        except ImportError:
            self.map_note.set("Install python3-pil.imagetk for aerial imagery")
            return
        self.layer_button.configure(text="Grid" if self.map.mode == "Aerial" else "Satellite")

    def tick(self):
        packet = self.receiver.status() if self.receiver else None
        if self.receiver:
            self.fence_sync_status.set(self.receiver.sync_status)
        self.telemetry.set_readings(packet, self.point is not None)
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

        fences = (self.selected_fence(), self.selected_keep_out())
        fence_packet = packet if packet is not None and self.receiver.recent(packet) else None
        results = [(monitor, fence, *monitor.sample(fence, fence_packet))
                   for fence, monitor in zip(fences, (self.fence_monitor, self.keep_out_monitor)) if fence is not None]
        if results:
            monitor, fence, status, _ = max(results, key=lambda result: result[0].priority)
            priority = monitor.priority
            rule = "Keep out" if fence["mode"] == "outside" else "Stay inside"
            extra = " · 2 fences active" if all(fences) else ""
            if self.drawing is None:
                self.fence_message.set(f"{fence['name']} · {rule} · {status}{extra}")
                self.fence_notice.configure(foreground="#ff9a8a" if priority == 5 else "#ffda91" if priority else "#dfebf6")
            level = max(item[3] for item in results)
            if level and self.alerts_enabled:
                if self.audio_player:
                    threading.Thread(target=play_alert, args=(self.audio_player, level), daemon=True).start()
                else:
                    self.root.bell()
        if fence_packet is not None:
            self.update_collar_fence(fence_packet, results)
        else:
            self.return_warnings.pause()
        command = self.receiver.command_status() if self.receiver else ""
        if time.monotonic() >= self.local_notice_until:
            self.command_message.set(command)
        fresh = packet is not None and packet["trusted"]
        trail = self.breadcrumbs.points if self.breadcrumbs.enabled else ()
        self.center_button.configure(state="normal" if self.point else "disabled")
        if self.screen is self.map_screen:
            self.map.set_collar(self.point, fresh, trail)
        if self.phone:
            self.phone_state = dict(link=packet is not None, point=self.point, fresh=fresh, trail=list(trail),
                                    metrics=self.metrics.get(), fences=[fence for fence in fences if fence is not None],
                                    fenceStatus=self.fence_message.get(),
                                    command=command)
        self.tick_job = self.root.after(350, self.tick)

    def update_collar_fence(self, packet, results):
        if packet.get("offlineFence"):
            return
        state = "unknown"
        distance = None
        priority = 0
        margin = 0
        reliable = (packet["trusted"] and not packet["accuracyPending"]
                    and packet["horizontalErrorM"] <= MAX_FENCE_ERROR_M)
        if results and reliable:
            monitor, fence, message, _ = max(results, key=lambda item: item[0].priority)
            priority, margin = monitor.priority, monitor.margin
            state = "outside" if priority == 5 else "near" if priority else "inside"
            if priority >= 4:
                pos = (packet["latitude"], packet["longitude"])
                distance = distance_meters(pos, self.base_point) / 0.3048 if self.base_point else monitor.distance
        now = time.monotonic()
        due = self.return_warnings.due(packet["sample"], distance, margin, priority == 5, now)
        can_repeat = priority == 5 and self.collar_alerts_enabled and now >= self.return_warnings.returning_until
        if self.collar_alerts_enabled:
            if due and self.receiver.signal("return" if packet.get("fenceControl") else "vibrate"):
                self.return_warnings.sent(now)
                self.telemetry.record_cue("Return cue", fence["name"], message)
            elif reliable and priority < 4:
                approach = max(results, key=lambda item: item[3], default=None)
                if approach and 0 < approach[3] < 4 and self.receiver.signal("beep"):
                    self.telemetry.record_cue("Approach beep", approach[1]["name"], approach[2])
        self.receiver.set_fence(packet, "return" if can_repeat else state,
                                monitor.distance if results and reliable else None)

    def close(self):
        if self.drawing is not None:
            self.confirm_leave_drawing(self.close)
            return
        self.root.after_cancel(self.tick_job)
        if self.phone:
            self.phone.close()
        self.disconnect()
        self.map.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", metavar="DEVICE", help="USB serial device of the base station")
    parser.add_argument("--windowed", action="store_true", help="Open in a window")
    parser.add_argument("--phone", nargs="?", const="auto", metavar="LAN_IP", help="Enable phone access on home Wi-Fi")
    options = parser.parse_args()
    root = tk.Tk()
    app = Dashboard(root, fullscreen=not options.windowed)
    if options.phone:
        app.start_phone(options.phone)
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
