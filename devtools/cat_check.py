"""CAT-only check of a connected radio. NEVER keys the transmitter.

    .venv\\Scripts\\python.exe devtools\\cat_check.py            (lists serial ports)
    .venv\\Scripts\\python.exe devtools\\cat_check.py COM5 qrplabs-qmx

It reads the radio's identity and state, moves the VFO by 1 kHz and back, and
(with --mode) switches mode and back. It sends no TX command, does not touch
RTS/DTR, and sends no audio, so it is safe with no antenna or dummy load.
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hertzmes.rig import Mode, RigError, models          # noqa: E402
from hertzmes.rig.detect import list_ports               # noqa: E402
from hertzmes.rig.presets import Preset, build_rig       # noqa: E402
from hertzmes.rig.transport import SerialTransport       # noqa: E402


def raw_query(port: str, baud: int, commands) -> None:
    """Show the radio's raw answers to read-only commands (ASCII CAT radios)."""
    t = SerialTransport(port, baud)
    try:
        for cmd in commands:
            t.flush_input()
            t.write((cmd + ";").encode("ascii"))
            reply = t.read_until(b";", 0.8)
            print(f"   {cmd + ';':6s} -> {reply.decode('ascii', 'replace')!r}")
    finally:
        t.close()


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("Serial ports:")
        for p in list_ports():
            print(f"   {p.device:8s} {p.description}  serial={p.serial_number or '-'}")
        print("\nRun again with a port and a model id, e.g.  cat_check.py COM5 qrplabs-qmx")
        return 0
    port = args[0]
    model_id = args[1] if len(args) > 1 else "qrplabs-qmx"
    model = models.get(model_id)
    print(f"Radio model: {model.label}   port: {port}   (no transmit commands will be sent)")
    if model.protocol in ("kenwood", "elecraft", "qrplabs", "yaesu"):
        print("Raw read-only queries:")
        raw_query(port, model.baud or 9600, ["ID", "FA", "MD", "IF"])
    rig = build_rig(Preset("check", model_id, port=port, baud=model.baud))
    try:
        rig.open()
    except RigError as e:
        print("FAILED to connect:", e)
        return 1
    try:
        st = rig.poll()
        print(f"Driver reads: {st.freq / 1e6:.6f} MHz  mode={st.mode.value if st.mode else '?'}  "
              f"transmitting={st.ptt}  S={st.smeter}")
        if st.ptt:
            print("The radio reports it is TRANSMITTING. Stopping without changing anything.")
            return 1
        start = st.freq
        rig.set_freq(start + 1000)
        time.sleep(0.3)
        moved = rig.poll().freq
        rig.set_freq(start)
        time.sleep(0.3)
        back = rig.poll().freq
        ok_freq = moved == start + 1000 and back == start
        print(f"Frequency set: +1 kHz read back {moved}, restored to {back}: "
              f"{'OK' if ok_freq else 'MISMATCH'}")
        ok_mode = True
        if "--mode" in sys.argv and st.mode:
            other = Mode.CW if st.mode != Mode.CW else Mode.USB
            rig.set_mode(other)
            time.sleep(0.4)
            seen = rig.poll().mode
            rig.set_mode(st.mode)
            time.sleep(0.4)
            restored = rig.poll().mode
            ok_mode = seen == other and restored == st.mode
            print(f"Mode set: {other.value} read back {seen.value if seen else '?'}, restored to "
                  f"{restored.value if restored else '?'}: {'OK' if ok_mode else 'MISMATCH'}")
        end = rig.poll()
        print(f"Final state: {end.freq / 1e6:.6f} MHz  mode={end.mode.value if end.mode else '?'}  "
              f"transmitting={end.ptt}")
        return 0 if ok_freq and ok_mode and not end.ptt else 1
    except RigError as e:
        print("CAT error:", e)
        return 1
    finally:
        rig.close()


if __name__ == "__main__":
    sys.exit(main())
