"""Touch entry dialog for Tk fields, independent of the desktop keyboard."""
import tkinter as tk
from tkinter import ttk


def edit_text(root, title, variable, numeric=False, on_save=None):
    existing = getattr(root, "_entry_panel", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        return
    panel = tk.Frame(root, background="#111c27")
    root._entry_panel = panel
    panel.place(x=0, y=0, relwidth=1, relheight=1)
    panel.lift()
    value = tk.StringVar(panel, variable.get())
    ttk.Label(panel, text=title, style="Title.TLabel").pack(pady=6)
    entry = ttk.Entry(panel, textvariable=value, font=("DejaVu Sans", 18))
    entry.pack(fill="x", padx=12, pady=8)
    entry.focus_set()
    keys = ttk.Frame(panel)
    keys.pack(expand=True, fill="both", padx=10)
    rows = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm.-"] if not numeric else ["123", "456", "789", "0.-"]
    upper = tk.BooleanVar(panel, False)
    def insert(character):
        if entry.selection_present():
            entry.delete("sel.first", "sel.last")
        entry.insert("insert", character.upper() if upper.get() else character)
    for row, letters in enumerate(rows):
        keys.rowconfigure(row, weight=1)
        for col, character in enumerate(letters):
            keys.columnconfigure(col, weight=1)
            ttk.Button(keys, text=character, width=2, command=lambda c=character: insert(c)).grid(
                row=row, column=col, sticky="nsew", padx=2, pady=2)
    controls = ttk.Frame(panel)
    controls.pack(fill="x", padx=10, pady=8)
    def backspace():
        if entry.selection_present():
            entry.delete("sel.first", "sel.last")
        elif entry.index("insert"):
            entry.delete(entry.index("insert") - 1)
    def save():
        if on_save is not None and on_save(value.get()) is False:
            return
        variable.set(value.get())
        panel.destroy()
    if not numeric:
        ttk.Checkbutton(controls, text="Shift", variable=upper).pack(side="left")
        ttk.Button(controls, text="Space", command=lambda: insert(" ")).pack(side="left")
    for label, action in (("⌫", backspace), ("Clear", lambda: value.set("")),
                          ("Cancel", panel.destroy), ("Done", save)):
        ttk.Button(controls, text=label, width=6, command=action).pack(side="left", expand=True, fill="x")
    entry.bind("<Escape>", lambda _: (panel.destroy(), "break")[-1])
    entry.bind("<Return>", lambda _: (save(), "break")[-1])
