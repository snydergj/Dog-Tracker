"""Compact live telemetry controls for the Pi touchscreen."""

import time
import tkinter as tk
from tkinter import ttk


# Pixel masks keep the icons legible on the Pi without a font or image dependency.
ICONS = (
    (  # GPS target
        "      #      ", "      #      ", "    #####    ", "   ##   ##   ",
        "  ##     ##  ", "  #   #   #  ", "###  ###  ###", "  #   #   #  ",
        "  ##     ##  ", "   ##   ##   ", "    #####    ", "      #      ",
        "      #      ",
    ),
    (  # Satellite
        "         #   ", "        # #  ", "       #   # ", "       ######",
        "     ##  # # ", "    # ##  #  ", "    ## #     ", " #   ##      ",
        "# #          ", "######   #   ", " #   # ##    ", "  # #   #    ",
        "   #    #    ",
    ),
    (  # Received signal
        "             ", "           ##", "           ##", "           ##",
        "       ##  ##", "       ##  ##", "       ##  ##", "   ##  ##  ##",
        "   ##  ##  ##", "   ##  ##  ##", "## ##  ##  ##", "## ##  ##  ##",
        "## ##  ##  ##",
    ),
    (  # Signal-to-noise
        "             ", "     ##      ", "     ##      ", "    #  #     ",
        "    #  #     ", "### #  #   ##", "   #    # #  ", "        # #  ",
        "        # #  ", "         #   ", "         #   ", "             ",
        "             ",
    ),
)


class TelemetryStrip(ttk.Frame):
    def __init__(self, nav, root):
        super().__init__(nav, width=1)
        self.nav = nav
        self.pack_propagate(False)
        style = ttk.Style(self)
        style.configure("Telemetry.TButton", font=("DejaVu Sans", 10, "bold"),
                        background="#1b303d", foreground="#ecf7ff", padding=(6, 8))
        style.configure("TelemetryValue.TLabel", font=("DejaVu Sans", 11, "bold"), foreground="#b8e8dc")
        self.detail_panel = ttk.Frame(root, padding=(12, 8), relief="solid", borderwidth=1)
        ttk.Label(self.detail_panel, text="Collar telemetry", style="Title.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 6))
        ttk.Button(self.detail_panel, text="Close", width=-5, command=self.dismiss).grid(
            row=0, column=1, sticky="e", pady=(0, 6))
        self.details = []
        for row, label in enumerate(("Position", "Satellites", "LoRa signal (RSSI)", "Signal-to-noise (SNR)",
                                     "GPS dilution (HDOP)", "GPS horizontal error", "Collar battery"), start=1):
            value = tk.StringVar(self, "—")
            self.details.append(value)
            ttk.Label(self.detail_panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 15), pady=2)
            ttk.Label(self.detail_panel, textvariable=value, style="TelemetryValue.TLabel", width=19,
                      anchor="e").grid(row=row, column=1, sticky="e", pady=2)
        self.last_cue = tk.StringVar(self, "No automatic collar cue queued this session.")
        ttk.Label(self.detail_panel, textvariable=self.last_cue, wraplength=350).grid(
            row=len(self.details) + 1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self.chips = ttk.Frame(self)
        self.chip_values = [tk.StringVar(self, "—") for _ in ICONS]
        self.icons = [self.make_icon(mask) for mask in ICONS]
        for value, icon in zip(self.chip_values, self.icons):
            ttk.Button(self.chips, textvariable=value, image=icon, compound="left", width=-5,
                       style="Telemetry.TButton", command=self.toggle_details).pack(side="left", padx=1)
        self.compact = ttk.Button(self, text="Stats", image=self.icons[0], compound="left", width=-5,
                                  style="Telemetry.TButton", command=self.toggle_details)
        self.configure(height=self.compact.winfo_reqheight())
        self.bind("<Configure>", self.layout)
        self.after_idle(self.layout)
        self.set_readings(None, False)

    def make_icon(self, mask):
        icon = tk.PhotoImage(master=self, width=17, height=17)
        for y, row in enumerate(mask, start=2):
            for x, pixel in enumerate(row, start=1):
                if pixel == "#":
                    icon.put("#95dbc9", to=(x, y))
        return icon

    def layout(self, _event=None):
        visible = self.chips if self.winfo_width() >= self.chips.winfo_reqwidth() else self.compact
        if not visible.winfo_manager():
            self.chips.pack_forget()
            self.compact.pack_forget()
            visible.pack(anchor="center")

    def toggle_details(self):
        if not self.dismiss():
            y = self.nav.winfo_y() + self.nav.winfo_height() + 4
            self.detail_panel.place(relx=1, x=-8, y=y, anchor="ne")
            self.detail_panel.lift()

    def dismiss(self):
        if self.detail_panel.winfo_manager():
            self.detail_panel.place_forget()
            return True
        return False

    def record_cue(self, cue, fence, reason):
        self.last_cue.set(f"{time.strftime('%H:%M:%S')} · {cue} queued\n{fence} · {reason}")

    def set_readings(self, packet, last_position):
        if packet is None:
            short_fix = "Last" if last_position else "Wait"
            position = "Last known fix" if last_position else "Waiting for collar"
            chips = (short_fix, "—", "—", "—")
            details = (position, "—", "—", "—", "—", "—", "—")
        else:
            short_fix, position = ("Fix", "GPS fix") if packet["trusted"] else ("Search", "Acquiring GPS")
            sats = str(packet["satellites"]) if packet["satellites"] >= 0 else "—"
            rssi, snr = f"{packet['rssi']:.0f}", f"{packet['snr']:.1f}"
            hdop = f"{packet['hdop']:.2f}" if packet["hdop"] > 0 else "—"
            error = f"{packet['horizontalErrorM']:.1f} m" if packet["horizontalErrorM"] > 0 else "—"
            voltage = f"{packet['batteryMv'] / 1000:.2f} V" if packet["batteryMv"] else "—"
            chips = (short_fix, sats, rssi, snr)
            details = (position, sats, f"{rssi} dBm", f"{snr} dB", hdop, error, voltage)
        self.compact.configure(text=f"Stats · {details[-1]}" if packet and packet["batteryMv"] else "Stats")
        for variable, value in zip(self.chip_values + self.details, chips + details):
            if variable.get() != value:
                variable.set(value)
