"""Download verified GitHub release images and prepare a settings-preserving web installer."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import urllib.request

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent / "_flasher-site"
API = "https://api.github.com/repos/snydergj/Dog-Tracker/releases/latest"


def download(url):
    headers = {"User-Agent": "Jamboni-flasher"}
    if url == API and os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read()


def app_image(image):
    assert image[0] == 0xe9 and 0 < image[1] <= 16, "Invalid ESP image"
    cursor, checksum = 24, 0xef
    for _ in range(image[1]):
        size = struct.unpack_from("<I", image, cursor + 4)[0]
        cursor += 8
        assert cursor + size <= len(image), "Truncated ESP image"
        for byte in image[cursor:cursor + size]:
            checksum ^= byte
        cursor += size
    cursor |= 15
    assert image[cursor] == checksum, "ESP checksum mismatch"
    cursor += 1
    if image[23]:
        assert hashlib.sha256(image[:cursor]).digest() == image[cursor:cursor + 32], "ESP digest mismatch"
        cursor += 32
    return image[:cursor]


def main():
    release = json.loads(download(API))
    version = release["tag_name"]
    assert version.startswith("v") and all(c in "0123456789." for c in version[1:])
    target = OUT / "firmware" / version
    target.mkdir(parents=True, exist_ok=True)
    for role, name in (("collar", "heltec-wireless-tracker-v2-usb.bin"),
                       ("base", "heltec-wireless-tracker-v2-base-usb.bin")):
        asset = next(asset for asset in release["assets"] if asset["name"] == name)
        data = download(asset["browser_download_url"])
        assert asset.get("digest") == "sha256:" + hashlib.sha256(data).hexdigest(), "Release digest mismatch"
        # Standard Jamboni 8 MB layout. Skip NVS at 0x9000..0xdfff.
        entries = [struct.unpack_from("<HBBII16sI", data, offset)
                   for offset in range(0x8000, 0x8000 + 32 * 8, 32)
                   if data[offset:offset + 2] == b"\xaa\x50"]
        assert any(e[1:5] == (1, 2, 0x9000, 0x5000) for e in entries), "Unexpected NVS layout"
        assert any(e[1:5] == (0, 0x10, 0x10000, 0x330000) for e in entries), "Unexpected app layout"
        chunks = [(0, app_image(data)), (0x8000, data[0x8000:0x9000]),
                  (0xe000, data[0xe000:0x10000]), (0x10000, app_image(data[0x10000:]))]
        parts = []
        for offset, chunk in chunks:
            filename = f"{role}-{offset:x}.bin"
            (target / filename).write_bytes(chunk)
            parts.append({"path": filename, "offset": offset})
        manifest = {"name": f"Jamboni {role}", "version": version,
                    "new_install_prompt_erase": True, "new_install_improv_wait_time": 0,
                    "builds": [{"chipFamily": "ESP32-S3", "parts": parts}]}
        (target / f"{role}.json").write_text(json.dumps(manifest), encoding="utf-8")
    for filename in ("index.html", "flasher.mjs"):
        shutil.copyfile(ROOT / filename, OUT / filename)
    (OUT / "release.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    print(f"Prepared verified {version} collar and base installers")


if __name__ == "__main__":
    main()
