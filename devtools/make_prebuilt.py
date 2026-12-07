"""Put a fresh Arduino build of the Open Rotator firmware into firmware/prebuilt/.

    arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=min_spiffs --output-dir BUILD firmware/OpenRotator
    python devtools/make_prebuilt.py BUILD "USB, Bluetooth and WiFi (Ethernet is switched off in this build)" "arduino-cli 1.6.0, esp32:esp32 3.3.13"

For the V2 carrier board's firmware (firmware/OpenRotatorV2) add the sketch's name as a fourth
argument; its image goes to firmware/prebuilt_v2/, never beside the V1 one:

    arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=min_spiffs --output-dir BUILD2 firmware/OpenRotatorV2
    python devtools/make_prebuilt.py BUILD2 "USB, Bluetooth and WiFi" "arduino-cli 1.6.0, esp32:esp32 3.3.13" OpenRotatorV2

It copies OpenRotator.ino.merged.bin without its blank tail, checks that the program in it
is the build's own OpenRotator.ino.bin and that the settings area sits where the loader
expects, writes manifest.json, and removes the image it replaces.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREBUILT = ROOT / "firmware" / "prebuilt"
SOURCE = ROOT / "firmware" / "OpenRotator" / "OpenRotator.ino"
APP_AT = 0x10000


def partitions(image: bytes) -> dict[str, tuple[int, int]]:
    out = {}
    for i in range(0x8000, 0x8C00, 32):
        entry = image[i:i + 32]
        if entry[:2] != b"\xaa\x50":
            break
        offset, size = struct.unpack("<II", entry[4:12])
        out[entry[12:28].rstrip(b"\0").decode()] = (offset, size)
    return out


BOARDS = {1: "the V1 build (AS5600 encoders, no carrier board)",
          2: "the V2 carrier board, rev C (MT6701 encoders, GPS, IMU, battery monitor)"}


def main() -> None:
    global PREBUILT, SOURCE
    build, links, built_with = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    sketch = sys.argv[4] if len(sys.argv) > 4 else "OpenRotator"
    SOURCE = ROOT / "firmware" / sketch / f"{sketch}.ino"
    if sketch != "OpenRotator":
        PREBUILT = ROOT / "firmware" / "prebuilt_v2"
        PREBUILT.mkdir(exist_ok=True)
    merged = (build / f"{sketch}.ino.merged.bin").read_bytes()
    app = (build / f"{sketch}.ino.bin").read_bytes()
    source = SOURCE.read_bytes()
    version = re.search(rb'#define FW_VERSION "([^"]+)"', source).group(1).decode()
    assert merged[0x1000] == 0xE9 and merged[APP_AT] == 0xE9, "not an ESP32 flash image"
    assert merged[APP_AT:APP_AT + len(app)] == app, "the merged image does not hold this build's program"
    assert version.encode() in app, "the build is not of this source's version"
    parts = partitions(merged)
    assert parts.get("nvs") == (0x9000, 0x5000), f"settings area moved: {parts}"
    assert parts.get("app0", (0, 0))[0] == APP_AT, parts
    two_slots = "app1" in parts
    assert len(app) <= parts["app0"][1], "the program does not fit its slot"
    data = merged[:APP_AT + len(app)]
    kinds = "-".join(k for k, word in (("usb", "USB"), ("bt", "Bluetooth"), ("wifi", "WiFi"), ("eth", "Ethernet"))
                     if re.search(rf"\b{word}\b", links.split("(")[0]))
    name = f"OpenRotator-{version}-{kinds}-esp32.bin"
    for old in PREBUILT.glob("OpenRotator-*.bin"):
        old.unlink()
    (PREBUILT / name).write_bytes(data)
    family = int(version.split(".")[0])
    assert (family >= 2) == (sketch != "OpenRotator"), "a 2.x firmware belongs to the V2 sketch, and only there"
    manifest = {
        "name": "OpenRotator", "version": version, "family": family, "board": BOARDS.get(family, ""),
        "chip": "ESP32", "file": name, "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "app_offset": APP_AT, "app_size": len(app), "app_md5": hashlib.md5(app).hexdigest(),
        "update_over_link": two_slots,
        "links": links, "built_with": built_with, "built": datetime.date.today().isoformat(),
        "layout": ("bootloader 0x1000, partition table 0x8000, settings (not written) 0x9000-0xdfff, "
                   f"otadata 0xe000, program 0x10000 (slot {parts['app0'][1]:#x})"
                   + (f", second program slot {parts['app1'][0]:#x}" if two_slots else "")),
    }
    (PREBUILT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(name, len(data), "bytes; program", len(app), "bytes; partitions:", parts)


if __name__ == "__main__":
    main()
