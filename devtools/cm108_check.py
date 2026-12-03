"""Look at a sound interface that keys a radio through its own chip (a Digirig Lite), by hand.

    .venv\\Scripts\\python.exe devtools\\cm108_check.py
        lists the interfaces of this kind and their sound devices. Opens nothing, writes nothing.

    .venv\\Scripts\\python.exe devtools\\cm108_check.py --open
        also opens the keying pin's handle and says how long a report the chip wants. Still
        writes nothing: the pin is left exactly as it was.

    .venv\\Scripts\\python.exe devtools\\cm108_check.py --level 5
        listens to the interface's receive sound for that many seconds and prints its level.
        Receive only.

    .venv\\Scripts\\python.exe devtools\\cm108_check.py --key 2 --allow-tx [--tone]
        KEYS THE RADIO for that many seconds (10 at most) and unkeys it. With --tone an 800 Hz
        tone is played to the interface meanwhile. Only with an antenna or a dummy load on the
        radio, on a frequency you may use, and with you watching it: it will not key without
        --allow-tx.

With more than one interface connected add  --sound "2- USB Audio Device"  (part of its name).
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hertzmes import audio  # noqa: E402
from hertzmes.rig import cm108  # noqa: E402


def pick(found, part):
    if part:
        found = [d for d in found if any(part.casefold() in s.casefold() for s in d.sounds)]
    if len(found) != 1:
        sys.exit(f"{len(found)} interfaces match: say which with --sound")
    return found[0]


def level(dev, seconds):
    import numpy as np

    sd = audio._sd()
    ins, _ = audio.list_devices()
    name = dev.sound(ins)
    if not name:
        sys.exit("that interface has no receive sound device")
    idx = audio._find_device(sd, name, True)
    rate = int(sd.query_devices(idx)["default_samplerate"])
    got = []
    with audio.radio_stream(sd, sd.InputStream, idx, channels=1, samplerate=rate, dtype="float32",
                            callback=lambda data, *_: got.append(data.copy())):
        end = time.time() + seconds
        while time.time() < end:
            time.sleep(1.0)
            if got:
                x = np.concatenate(got[-max(1, len(got) // max(1, int(seconds))):])[:, 0]
                rms, peak = float(np.sqrt(np.mean(x * x))), float(np.max(np.abs(x)))
                print(f"  {name}: rms {20 * math.log10(max(rms, 1e-9)):6.1f} dBFS, "
                      f"peak {20 * math.log10(max(peak, 1e-9)):6.1f} dBFS", flush=True)


def key(dev, seconds, tone):
    seconds = min(float(seconds), 10.0)
    stream = None
    if tone:
        import numpy as np

        sd = audio._sd()
        _, outs = audio.list_devices()
        name = dev.sound(outs)
        if not name:
            sys.exit("that interface has no transmit sound device")
        idx = audio._find_device(sd, name, False)
        rate = int(sd.query_devices(idx)["default_samplerate"])
        phase = [0]

        def play(out, frames, *_):
            t = (phase[0] + np.arange(frames)) / rate
            out[:, 0] = 0.3 * np.sin(2 * math.pi * 800 * t)
            phase[0] += frames

        stream = audio.radio_stream(sd, sd.OutputStream, idx, channels=1, samplerate=rate, dtype="float32",
                                    callback=play)
    line = cm108.Line(dev)
    try:
        if stream is not None:
            stream.start()
        print(f"KEYED for {seconds:.0f} s", flush=True)
        line.set_line("cm108", True)
        time.sleep(seconds)
    finally:
        line.close()
        if stream is not None:
            stream.stop()
            stream.close()
        print("unkeyed", flush=True)


def main():
    ap = argparse.ArgumentParser(description="Sound interface with its own keying pin: look, listen, key.")
    ap.add_argument("--sound", default="", help="part of the interface's sound device name")
    ap.add_argument("--open", action="store_true", help="open the pin's handle (writes nothing)")
    ap.add_argument("--level", type=float, default=0, help="seconds of receive sound to measure")
    ap.add_argument("--key", type=float, default=0, help="seconds to key the radio (needs --allow-tx)")
    ap.add_argument("--tone", action="store_true", help="play an 800 Hz tone while keyed")
    ap.add_argument("--allow-tx", action="store_true", help="yes: an antenna or dummy load is on the radio")
    a = ap.parse_args()

    found = cm108.devices()
    if not found:
        sys.exit("No C-Media sound interface with a keying pin is connected.")
    alone = cm108.standalone()
    for d in found:
        print(f"{d.label}   [{d.vid:04X}:{d.pid:04X}]")
        for s in d.sounds:
            print(f"    {s}")
        print("    no serial chip beside it: it keys by this pin (a Digirig Lite)" if d in alone else
              "    a Silicon Labs serial port is connected too: a Digirig Mobile keys by that port's RTS,"
              " and a radio with a serial port of its own by CAT, not by this pin")
    if a.open:
        d = pick(found, a.sound)
        h = cm108.backend.open(d.path)
        print(f"opened; the chip takes output reports of {h._len} bytes; nothing written")
        h.close()
    if a.level:
        level(pick(found, a.sound), a.level)
    if a.key:
        if not a.allow_tx:
            sys.exit("Not keyed: add --allow-tx once an antenna or dummy load is on the radio.")
        key(pick(found, a.sound), a.key, a.tone)


if __name__ == "__main__":
    main()
