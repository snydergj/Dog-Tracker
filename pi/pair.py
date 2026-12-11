"""Set the same LoRa key on each Heltec over USB without displaying it."""

import argparse
import os
from pathlib import Path
import re
import secrets
import time

from lora import open_serial


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="USB serial device")
    parser.add_argument("--key-file", type=Path, default=Path.home() / ".dog-tracker-lora-key")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--lora-only", action="store_true", help="Turn off collar Wi-Fi after reset")
    mode.add_argument("--wifi", action="store_true", help="Restore collar Wi-Fi after reset")
    mode.add_argument("--outputs", choices=("off", "buzzer", "motor", "both"),
                      help="Enable wired collar driver outputs after reset")
    args = parser.parse_args()
    if args.lora_only:
        command = b"LORA ONLY"
    elif args.wifi:
        command = b"LORA WIFI"
    elif args.outputs:
        mask = ("off", "buzzer", "motor", "both").index(args.outputs)
        command = f"LORA OUTPUTS {mask}".encode("ascii")
    else:
        try:
            with open(os.open(args.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
                output.write(secrets.token_hex(32) + "\n")
        except FileExistsError:
            pass
        key = args.key_file.read_bytes().strip()
        if not re.fullmatch(rb"[0-9a-fA-F]{64}", key):
            parser.error("The key file must contain exactly 64 hexadecimal characters")
        command = b"LORA KEY " + key

    with open_serial(args.port) as port:
        port.write(b"\n" + command + b"\n")
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            reply = port.read_until(b"\n", 384).strip()
            if reply == b"LORA SAVED; press RST":
                print("Settings saved. Press RST on this Heltec.")
                return
            if reply == b"LORA ERROR settings":
                parser.exit(1, "The Heltec rejected the setting. Pair and reset before selecting LoRa-only mode.\n")
    parser.exit(1, "No acknowledgement. Check the firmware, cable and serial device.\n")


if __name__ == "__main__":
    main()
