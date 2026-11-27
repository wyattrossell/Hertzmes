"""Flash an ESP32 DevKit whose auto-program circuit does not work (BOOT must be held by hand).

    python devtools/flash_openrotator.py COM4 build/OpenRotator.ino.merged.bin [backup.bin] [wait_seconds]

Needs `esptool` 5.x and `pyserial` in the Python that runs it. What it does, in one
connection, so BOOT only has to be held once:

  1. Resets the board about once a second and watches its boot message until it reports
     download mode. Hold the board's BOOT button until this script says it has it.
  2. If a backup path is given and the file does not exist yet, reads the whole 4 MB flash
     into it (what was on the board before).
  3. Writes the image at address 0 (a "merged" image: bootloader, partition table, app).
  4. Resets the board so the new firmware starts.

The image comes from:  arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=huge_app
                       --output-dir build firmware/OpenRotator
"""
import os
import sys
import time

import serial
from esptool.cmds import attach_flash, detect_chip, read_flash, reset_chip, run_stub, write_flash

FLASH_SIZE = 0x400000
BAUD = 230400            # 460800 dropped data part-way through a read on a CH340 board
CHUNK = 0x20000


def backup_flash(esp, path: str) -> bool:
    """Read the whole flash in pieces, asking again for a piece that fails. False if it cannot be read."""
    data = bytearray()
    for start in range(0, FLASH_SIZE, CHUNK):
        for attempt in range(4):
            try:
                piece = read_flash(esp, start, CHUNK, None, no_progress=True)
                break
            except Exception as e:              # a dropped packet: settle, clear the line, ask again
                print(f"  read of 0x{start:06x} failed ({e}); retrying", flush=True)
                time.sleep(0.5)
                esp.flush_input()
        else:
            return False
        data += piece
        print(f"  backed up {len(data) * 100 // FLASH_SIZE}%", flush=True)
    with open(path, "wb") as f:
        f.write(data)
    return True


def wait_for_download_mode(port: str, timeout: float) -> bool:
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, 115200, 0.05
    s.dtr = False
    s.rts = False
    s.open()
    try:
        end = time.time() + timeout
        tries = 0
        while time.time() < end:
            s.reset_input_buffer()
            s.rts = True                 # EN low: reset
            time.sleep(0.12)
            s.rts = False
            until, buf = time.time() + 0.8, b""
            while time.time() < until:
                buf += s.read(2048)
            if b"DOWNLOAD" in buf or b"waiting for download" in buf:
                return True
            tries += 1
            if tries % 10 == 0:
                print(f"waiting for BOOT to be held... ({end - time.time():.0f} s left)", flush=True)
        return False
    finally:
        s.close()


def main() -> int:
    port, image = sys.argv[1], sys.argv[2]
    backup = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != "-" else ""
    wait = float(sys.argv[4]) if len(sys.argv) > 4 else 180.0
    if not os.path.isfile(image):
        print("no such image:", image)
        return 2
    print(f"HOLD THE BOOT BUTTON on the board now (watching {port} for up to {wait:.0f} s)...", flush=True)
    if not wait_for_download_mode(port, wait):
        print("TIMED OUT: the board never reported download mode. Nothing was changed.", flush=True)
        return 1
    print("Board is in download mode. YOU CAN LET GO OF BOOT.", flush=True)
    esp = detect_chip(port, 115200, connect_mode="no-reset")
    try:
        print("chip:", esp.get_chip_description(), flush=True)
        esp = run_stub(esp)
        attach_flash(esp)
        esp.change_baud(BAUD)
        if backup and not os.path.exists(backup):
            print("backing up what is on the board to", backup, flush=True)
            if backup_flash(esp, backup):
                print("backup size:", os.path.getsize(backup), flush=True)
            else:
                print("BACKUP FAILED: carrying on without one", flush=True)
        print("writing", image, flush=True)
        write_flash(esp, [(0x0, image)])
        print("resetting into the new firmware", flush=True)
        reset_chip(esp, "hard-reset")
    finally:
        esp._port.close()
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
