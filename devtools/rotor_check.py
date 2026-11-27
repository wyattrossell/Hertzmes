"""Read-only check of a connected OpenRotator controller. NEVER commands a move.

    .venv\\Scripts\\python.exe devtools\\rotor_check.py                   (lists serial ports)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3              (probe at 9600 baud)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 --baud 115200
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 --listen     (send nothing at all)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 --scan       (try the usual bauds)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 --watch 60   ($STAT every 0.4 s)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 --cycle      (does it survive a reopen?)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 180 --await  (wait through a power cycle)
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 "$GET" --send
    .venv\\Scripts\\python.exe devtools\\rotor_check.py COM3 az+ 1.0 --jog --allow-motion

--send will not pass a command that can turn a motor (W, M, R, L, U, D, rotctld P)
or erase the settings ($DEFAULTS) unless --allow-motion is also given.

--watch is the wiring tool: it prints a line whenever any status field changes, so you
can turn an axis by hand, or plug the 12 V in, and see at once whether the controller
notices. It still only reads.

It shows the controller's boot text verbatim, then its raw answers to the three
read-only commands ($VER, $STAT, C2) and, as a fallback, the two read-only rotctld
ones (_, p) in case the firmware speaks that protocol on the cable as well.

It sends no W, P, S, $AZ, $LEVEL, $MOTORS or $CLEAR, and the serial port is opened
with RTS and DTR low, so nothing here can turn a motor.
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hertzmes import openrotator as orot                 # noqa: E402
from hertzmes.rig import RigError                        # noqa: E402
from hertzmes.rig.detect import list_ports               # noqa: E402
from hertzmes.rig.transport import SerialTransport       # noqa: E402

BAUDS = [9600, 115200, 19200, 38400, 57600, 230400]
READ_ONLY_CR = ["$VER", "$STAT", "C2"]           # GS-232 style: command ends in CR
READ_ONLY_LF = ["_", "p"]                        # rotctld style: command ends in LF
BOOT_WINDOW_S = 2.5
REPLY_WINDOW_S = 1.0


def show(label: str, raw: bytes) -> None:
    """Raw bytes first (that is what debugging wiring needs), then the printable text."""
    print(f"   {label:9s} -> {raw!r}")
    text = raw.decode("ascii", "replace").strip()
    if text and repr(raw)[2:-1] != text:
        print(f"   {'':9s}    as text: {text}")


def listen(t: SerialTransport, seconds: float, what: str) -> bytes:
    print(f"Listening {seconds:.1f} s for {what} (nothing is being sent):")
    raw = t.read_window(seconds)
    if raw:
        show("heard", raw)
    else:
        print("   nothing arrived")
    return raw


def ask(t: SerialTransport, cmd: str, term: bytes) -> bytes:
    t.flush_input()
    t.write(cmd.encode("ascii") + term)
    return t.read_window(REPLY_WINDOW_S)


def probe(port: str, baud: int, quiet: bool = False) -> dict[str, bytes]:
    """Open, listen, then ask the read-only commands. Returns command -> raw reply."""
    if not quiet:
        print(f"\n--- {port} at {baud} baud ---")
    t = SerialTransport(port, baud)
    replies: dict[str, bytes] = {}
    try:
        boot = listen(t, BOOT_WINDOW_S if not quiet else 0.5,
                      "boot text or an unprompted report")
        replies["(boot)"] = boot
        for cmd in READ_ONLY_CR:
            replies[cmd] = ask(t, cmd, b"\r")
            show(cmd, replies[cmd])
        if not any(replies[c] for c in READ_ONLY_CR):
            print("   no answer to any GS-232 command; trying the rotctld ones on the cable")
            for cmd in READ_ONLY_LF:
                replies[cmd] = ask(t, cmd, b"\n")
                show(cmd, replies[cmd])
    finally:
        t.close()
    return replies


def interpret(replies: dict[str, bytes]) -> bool:
    """Say what the answers mean. True if something recognisable came back."""
    known = False
    stat = orot.parse_stat(replies.get("$STAT", b"").decode("ascii", "replace"))
    if stat:
        known = True
        print("\nStatus:", orot.describe(stat) or "(no fields recognised)")
        cal = stat.get("CAL")
        if cal is not None and cal != "3":
            print(f"   CAL={cal}: not fully calibrated (3 = north set and levelled). "
                  f"It will refuse targets until both are done.")
        if (orot.stat_number(stat, "BATT") or 99) < orot.LOW_BATTERY_V:
            print("   battery reads low: the motors may be refused")
        if stat.get("STATE", "").upper() not in ("IDLE", "MOVING", ""):
            print("   " + orot.refusal_reason(stat))
        unknown = sorted(set(stat) - {"STATE", "FAULT", "CAL", "AZ", "AZU", "EL", "TAZ", "TEL",
                                      "ENCAZ", "ENCEL", "BATT", "VER"})
        if unknown:
            print(f"   fields Hertzmes does not use: {', '.join(unknown)}")

    for cmd in ("$VER", "_"):
        text = replies.get(cmd, b"").decode("ascii", "replace").strip()
        if orot.parse_version(text) is not None:
            known = True
            bundled = orot.bundled_version()
            print(f"\nFirmware: {text}   bundled in Hertzmes: {bundled or 'none (no .ino here)'}")
            notice = orot.firmware_notice(text, bundled)
            if notice:
                print("   " + notice)
            break

    pos = orot.OpenRotatorSerial._AZEL.search(replies.get("C2", b""))      # the pattern is bytes
    if pos:
        known = True
        print(f"\nPosition from C2: azimuth {int(pos.group(1))}°, "
              f"elevation {int(pos.group(2))}°")
    elif replies.get("p"):
        print("\nIt answered the rotctld 'p' but not GS-232 'C2': the firmware is speaking "
              "rotctld on the cable. Hertzmes expects GS-232 on USB and Bluetooth.")
    return known


JOG_CMD = {"az+": "R", "az-": "L", "el+": "U", "el-": "D"}


def _stat(t: SerialTransport, timeout: float = 0.4) -> dict[str, str]:
    """One $STAT, quickly (the jog test cannot afford the normal 1 s window)."""
    t.flush_input()
    t.write(b"$STAT\r")
    return parse_stat_bytes(t.read_until(b"\n", timeout))


def parse_stat_bytes(raw: bytes) -> dict[str, str]:
    return orot.parse_stat(raw.decode("ascii", "replace"))


def jog_test(port: str, baud: int, which: str, seconds: float, allow: bool) -> int:
    """Clear the fault and jog one axis briefly, watching the encoder follow.

    $CLEAR and the jog go out in one port session on purpose: with a magnet missing
    the encoder fault comes back within a second and hard-stops both axes, and a
    second connection would spend longer than that just settling.

    A jog needs no calibration (unlike a target), but an UNCALIBRATED jog has no soft
    limits: it asks for 720 degrees and is stopped only by the command timeout, the
    stall detector, or a fault. Hence the explicit stop at the end, always.
    """
    if which not in JOG_CMD:
        print(f"jog must be one of {', '.join(JOG_CMD)}")
        return 1
    if not allow:
        print("REFUSED: a jog turns a motor. Add --allow-motion, and only with the rotator "
              "in sight and a hand on the power.")
        return 1
    cmd = JOG_CMD[which]
    axis = "AZ" if which.startswith("az") else "EL"
    enc = "ENCAZ" if axis == "AZ" else "ENCEL"
    t = SerialTransport(port, baud)
    try:
        t.read_window(BOOT_WINDOW_S)
        before = _stat(t)
        print(f"before:  STATE={before.get('STATE')} FAULT={before.get('FAULT')} "
              f"{axis}={before.get(axis)} {enc}={before.get(enc)}")
        t.flush_input()
        t.write(b"$CLEAR\r")
        cleared = t.read_until(b"\n", 0.6).decode("ascii", "replace").strip()
        print(f"$CLEAR -> {cleared}")
        t.flush_input()
        t.write(cmd.encode("ascii") + b"\r")                 # jog now, before the fault returns
        reply = t.read_until(b"\n", 0.25)
        if b"?>" in reply:
            print(f"the controller REFUSED {cmd} (?>): it is still blocked. Nothing moved.")
            return 1
        print(f"{cmd} accepted (silence means accepted). Jogging for {seconds:.1f} s:")
        start = time.monotonic()
        rows = []
        while time.monotonic() - start < seconds:
            st = _stat(t)
            if st:
                rows.append((time.monotonic() - start, st))
                print(f"  {rows[-1][0]:5.2f}s  STATE={st.get('STATE'):9s} FAULT={st.get('FAULT'):9s} "
                      f"{axis}={st.get(axis):>7s} {enc}={st.get(enc):>7s}")
    finally:
        try:
            t.flush_input()
            t.write(b"S\r")                                  # always stop, whatever happened
            time.sleep(0.2)
            final = _stat(t)
            print(f"stopped: STATE={final.get('STATE')} FAULT={final.get('FAULT')} "
                  f"{axis}={final.get(axis)} {enc}={final.get(enc)}")
        except RigError as e:
            print("could not read the final state:", e)
        t.close()

    steps = [float(r[1][axis]) for r in rows if r[1].get(axis)]
    moved_enc = {float(r[1].get(enc, "nan")) for r in rows if r[1].get(enc)}
    print()
    if len(set(steps)) > 1:
        span = max(steps) - min(steps)
        # The step count is what the firmware ASKED for, not what the shaft did.
        print(f"The step count moved {span:.1f} deg at the output, so the firmware did generate "
              f"step pulses. That is NOT proof the shaft turned.")
        print(f"Expect roughly {span * 6:.1f} deg at the motor itself through 6:1 gearing — a few "
              f"microsteps, easy to miss by eye. Feel the shaft or mark it; do not trust a glance.")
    else:
        print("The step count never changed. Nothing was stepped: see STATE / FAULT above.")
    if len(moved_enc) > 1:
        print(f"{enc} moved as well, so something really did turn.")
    else:
        print(f"{enc} did not move. Either the encoder is not coupled to this motor, or the "
              f"shaft did not turn: no coil current (VREF at factory setting gives anything "
              f"from none to too much), coils paired wrongly across OA1/OA2 and OB1/OB2, or a "
              f"disconnected coil. A motor given steps with no current is silent and still.")
    return 0


def refuse_reason(cmd: str) -> str:
    """Why this command will not be sent without --allow-motion ("" = it is safe)."""
    c = cmd.strip().upper()
    if c.startswith("$DEFAULTS"):
        return "$DEFAULTS erases every stored setting, including the calibration"
    if c.startswith("P ") or c.startswith("\\SET_POS"):
        return "a rotctld position command can turn a motor"
    if not c.startswith("$") and c[:1] in ("W", "M", "R", "L", "U", "D"):
        return f"{c[:1]} is a GS-232 command that can turn a motor"
    return ""


def send_one(port: str, baud: int, cmd: str, allow_motion: bool) -> int:
    """Send one command and show the reply. Motion is refused unless asked for."""
    why = refuse_reason(cmd)
    if why and not allow_motion:
        print(f"REFUSED: {why}.\nAdd --allow-motion if that is really what you want, and only "
              f"with the rotator in sight.")
        return 1
    if why:
        print(f"WARNING: {why}. Sending it because --allow-motion was given.")
    t = SerialTransport(port, baud)
    try:
        t.read_window(BOOT_WINDOW_S)
        raw = ask(t, cmd, b"\r")
    finally:
        t.close()
    show(cmd, raw)
    return 0 if raw else 1


def await_board(port: str, baud: int, seconds: float) -> int:
    """Wait for the controller to say anything, reopening the port as it comes and goes.

    This is the one to leave running while you reset or power-cycle the board: it
    survives the USB device disappearing, and timestamps every byte that arrives.
    It never sends anything.
    """
    print(f"Waiting up to {seconds:.0f} s on {port} at {baud} baud. Reset or power-cycle the "
          f"controller whenever you are ready; nothing is being sent.")
    start = time.monotonic()
    t: SerialTransport | None = None
    said_waiting = False
    heard = b""
    while time.monotonic() - start < seconds:
        now = time.monotonic() - start
        if t is None:
            try:
                t = SerialTransport(port, baud)
                print(f"{now:6.1f}  port open")
                said_waiting = False
            except RigError as e:
                if not said_waiting:
                    print(f"{now:6.1f}  {port} is not there (USB out?): {e}")
                    said_waiting = True
                time.sleep(1.0)
                continue
        try:
            raw = t.read_window(0.5)
        except RigError as e:                     # the USB device vanished under us
            print(f"{now:6.1f}  port lost: {e}")
            t.close()
            t = None
            continue
        if raw:
            heard += raw
            print(f"{now:6.1f}  {raw!r}")
            text = raw.decode("ascii", "replace").strip()
            if text and any(c.isprintable() for c in text):
                print(f"{'':6s}  as text: {text}")
    if t is not None:
        t.close()
    if not heard:
        print("\nNothing at all arrived. Either the board never restarted, or its TX line is not "
              "reaching this computer any more.")
        return 1
    if b"rst:" in heard or b"ets " in heard:
        print("\nThat is the ESP32's own ROM boot message: the chip restarted and its TX line "
              "reaches this computer. So the problem is in the sketch after boot, not the cable.")
    return 0


WATCHED = ["STATE", "FAULT", "CAL", "AZ", "EL", "ENCAZ", "ENCEL", "AZU", "BATT"]


def cycle(port: str, baud: int, times: int = 4) -> int:
    """Open, ask $VER, close, again. Does the controller survive Hertzmes letting go?

    An ESP32 board whose USB chip drives EN and GPIO0 can latch into its serial
    bootloader on the open or the close and then answer nothing until it is reset.
    If the first pass answers and a later one does not, that is what happened.
    """
    alive = []
    for n in range(1, times + 1):
        t = SerialTransport(port, baud)
        try:
            t.read_window(BOOT_WINDOW_S)
            raw = ask(t, "$VER", b"\r")
        finally:
            t.close()
        ok = orot.parse_version(raw.decode("ascii", "replace")) is not None
        alive.append(ok)
        print(f"   open {n}: {'answered ' + raw.decode('ascii', 'replace').strip() if ok else 'SILENT'}")
        time.sleep(1.0)
    if all(alive):
        print("\nIt survives being opened and closed: the USB link is sound.")
        return 0
    if alive[0] and not alive[-1]:
        print("\nIt answered at first and then went silent, so opening or closing the port is "
              "stopping the ESP32 (most likely its serial bootloader latching). Press reset to "
              "wake it. A board whose EN and GPIO0 are not driven by the USB chip, or a USB lead "
              "with those lines left off, would not do this.")
        return 1
    print("\nNo answer at all. Press the board's reset button and run this again.")
    return 1


def watch(port: str, baud: int, seconds: float) -> int:
    """Poll $STAT and report every change. Nothing is ever sent but $STAT."""
    t = SerialTransport(port, baud)
    boot = t.read_window(BOOT_WINDOW_S)                  # the same settle the driver allows
    if boot:
        show("at open", boot)
    print(f"Watching for {seconds:.0f} s. Turn an axis by hand, or connect the 12 V, and see "
          f"what moves.\n{'time':>6s}  " + "  ".join(f"{k:>7s}" for k in WATCHED))
    last: dict[str, str] = {}
    start = time.monotonic()
    shown = 0
    try:
        while time.monotonic() - start < seconds:
            now = time.monotonic() - start
            raw = ask(t, "$STAT", b"\r")
            stat = orot.parse_stat(raw.decode("ascii", "replace"))
            if not stat:
                print(f"{now:6.1f}  no answer: {raw!r}")
                time.sleep(0.4)
                continue
            fields = {k: stat.get(k, "-") for k in WATCHED}
            if fields != last or now - shown > 5.0:
                changed = {k for k in WATCHED if last and fields[k] != last[k]}
                print(f"{now:6.1f}  " + "  ".join(
                    f"{('>' + fields[k]) if k in changed else fields[k]:>7s}" for k in WATCHED))
                last, shown = fields, now
            time.sleep(0.4)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        t.close()
    print("\nA field marked > changed on that line.")
    return 0


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)   # --watch and --await must stream, not buffer
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if not args:
        print("Serial ports:")
        for p in list_ports():
            print(f"   {p.device:8s} {p.description}  serial={p.serial_number or '-'}")
        print("\nRun again with the controller's port, e.g.  rotor_check.py COM3")
        return 0

    port = args[0]
    baud = orot.BAUD
    if "--baud" in flags or any(a.startswith("--baud=") for a in flags):
        for i, a in enumerate(sys.argv):
            if a == "--baud":
                baud = int(sys.argv[i + 1])
            elif a.startswith("--baud="):
                baud = int(a.split("=", 1)[1])
    print(f"Open Rotator read-only check on {port}. No move will be commanded.")

    try:
        if "--watch" in flags:
            seconds = float(args[1]) if len(args) > 1 else 60.0
            return watch(port, baud, seconds)

        if "--jog" in flags:
            which = args[1] if len(args) > 1 else "az+"
            secs = float(args[2]) if len(args) > 2 else 1.0
            return jog_test(port, baud, which, secs, "--allow-motion" in flags)

        if "--send" in flags:
            if len(args) < 2:
                print('Give the command, e.g.  rotor_check.py COM3 "$SET batt_min 0" --send')
                return 1
            return send_one(port, baud, args[1], "--allow-motion" in flags)

        if "--await" in flags:
            return await_board(port, baud, float(args[1]) if len(args) > 1 else 180.0)

        if "--cycle" in flags:
            print("Opening and closing the port four times (read-only):")
            return cycle(port, baud)

        if "--listen" in flags:
            seconds = float(args[1]) if len(args) > 1 else 10.0
            t = SerialTransport(port, baud)
            try:
                raw = listen(t, seconds, "anything the controller says by itself")
            finally:
                t.close()
            if b"rst:" in raw or b"ets " in raw:
                print("\nThat is the ESP32's own boot message: the chip really did restart and its "
                      "TX line reaches this computer. Whatever is wrong is in the sketch after boot.")
            return 0

        if "--scan" in flags:
            for b in BAUDS:
                print(f"\n--- {port} at {b} baud ---")
                replies = probe(port, b, quiet=True)
                if interpret(replies):
                    print(f"\nThat is the one: {b} baud.")
                    return 0
            print("\nNo baud rate gave a recognisable answer.")
            return 1

        replies = probe(port, baud)
        ok = interpret(replies)
        if not ok:
            print("\nNothing recognisable. Things to check, in order:")
            print("   - is the controller running the OpenRotator sketch, or still blank?")
            print("   - is this the right COM port? (rotor_check.py with no arguments lists them)")
            print("   - is the sketch's Serial.begin() at this baud rate? Try --scan.")
            print("   - does the ESP32 need a moment after power-up? Run it again.")
            return 1

        print("\nNow the same thing through the Hertzmes driver (it only reads the position):")
        rotor = orot.OpenRotatorSerial(lambda: SerialTransport(port, baud))
        try:
            rotor.open()
            az, el = rotor.position()
            print(f"   driver connected: azimuth {az:.1f}°, elevation {el:.1f}°")
            print(f"   $STAT through the driver: {orot.describe(rotor.status()) or '(nothing)'}")
        except RigError as e:
            print(f"   driver FAILED: {e}")
            return 1
        finally:
            rotor.close()
        return 0
    except RigError as e:
        print("Serial error:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
