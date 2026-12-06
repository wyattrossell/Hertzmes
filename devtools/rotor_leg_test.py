"""Azimuth-only bench test for the Open Rotator. THIS MOVES THE MOTOR.

Moves azimuth in legs with the encoders ignored (so it works with no elevation sensor
fitted) and reads the azimuth encoder between legs, to compare the controller's step
count with what the rotator really did. Always sends S (stop) and releases the drivers
on the way out.

    .venv\\Scripts\\python.exe devtools\\rotor_leg_test.py COM4 0 60        one leg, 0 to 60
    .venv\\Scripts\\python.exe devtools\\rotor_leg_test.py COM4 60 0        the other way
    .venv\\Scripts\\python.exe devtools\\rotor_leg_test.py COM4 0           0 to 90 and back in legs

Arguments: port, the value the controller is told it is at now, then the targets
(0 to 90). It STORES settings in the controller: batt_min 0, az_vmax 6, az_min 0,
az_max 90, and leaves enc_check 1, no calibration, drivers released."""
import sys, time, serial

PORT = sys.argv[1]
SPEED = 6          # degrees a second
START = int(sys.argv[2])
LEGS = [int(x) for x in sys.argv[3:]] or [5, 15, 30, 45, 60, 75, 90, 75, 60, 45, 30, 15, 0]
STOP_ON_MISMATCH = "--go-on" not in sys.argv

s = serial.Serial(PORT, 9600, timeout=0.3)
time.sleep(0.3)
s.reset_input_buffer()


def ask(cmd, wait=0.6, quiet=False):
    s.reset_input_buffer()
    s.write((cmd + "\r").encode())
    end = time.time() + wait
    buf = b""
    while time.time() < end:
        buf += s.read(200)
        if buf.endswith(b"\n") and cmd != "$GET":
            break
    text = buf.decode(errors="replace").strip()
    if not quiet:
        print(f"   {cmd:<18} -> {text}")
    return text


def stat():
    t = ask("$STAT", quiet=True)
    d = {}
    for part in t.split():
        if "=" in part:
            k, v = part.split("=", 1)
            d[k] = v
    return d


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


def encoder():
    """Switch the encoders on just long enough to read azimuth, then off again."""
    ask("$SET enc_check 1", wait=1.5, quiet=True)
    vals = []
    for _ in range(3):
        time.sleep(0.15)
        vals.append(float(stat()["ENCAZ"]))
    ask("$SET enc_check 0", wait=1.5, quiet=True)
    ask("$CLEAR", wait=1.5, quiet=True)
    return vals[-1], max(vals) - min(vals)


def set_here(deg):
    a = ask(f"$AZ={deg}", quiet=True)
    b = ask("$LEVEL", quiet=True)
    if not (a.startswith("OK") and b.startswith("OK")):
        raise SystemExit(f"calibration refused: {a} / {b}")


def move(target):
    r = ask(f"M{target:03d}", quiet=True)
    if "ERR" in r or "?" in r:
        raise SystemExit(f"move to {target} refused: {r}")
    t0 = time.time()
    while time.time() - t0 < 30:
        time.sleep(0.5)
        d = stat()
        if d.get("STATE") == "FAULT":
            raise SystemExit(f"fault during the move: {d}")
        if abs(float(d["AZ"]) - target) < 0.3 and d.get("STATE") != "MOVING":
            time.sleep(0.4)          # let the mechanics settle
            return
        s.write(f"M{target:03d}\r".encode())     # keeps the command timeout from stopping it
        s.read(50)
    raise SystemExit(f"did not reach {target} in 30 s: {stat()}")


try:
    print("Settings:")
    ask("S")
    ask("$SET batt_min 0", wait=1.5)
    ask(f"$SET az_vmax {SPEED}", wait=1.5)
    ask("$SET az_min 0", wait=1.5)
    ask("$SET az_max 90", wait=1.5)
    ask("$SET enc_check 0", wait=1.5)
    ask("$CLEAR", wait=1.5)
    ask("$MOTORS ON")
    time.sleep(0.5)
    e_start, jit = encoder()
    print(f"Encoder at the start: {e_start:.1f} (jitter {jit:.1f})")
    set_here(START)
    d = stat()
    print(f"   before moving: STATE={d.get('STATE')} FAULT={d.get('FAULT')} CAL={d.get('CAL')}")
    if d.get("CAL") != "3" or d.get("FAULT") != "NONE":
        raise SystemExit("not ready to move")

    print("\n  step count   encoder   encoder change   expected")
    pos, e_prev = START, e_start
    for target in LEGS:
        move(target)
        e, jit = encoder()
        set_here(target)             # reading the encoder cleared the calibration
        got = wrap180(e - e_prev)
        want = target - pos
        print(f"  {pos:>3} -> {target:<3}   {e:7.1f}   {got:+8.1f}         {want:+d}"
              + (f"   (jitter {jit:.1f})" if jit > 0.5 else ""))
        if abs(abs(got) - abs(want)) > max(3.0, 0.4 * abs(want)):
            print("  the encoder did not follow the step count: stopping here")
            break
        pos, e_prev = target, e
    print(f"\nEncoder at the end: {e_prev:.1f}; start was {e_start:.1f}; "
          f"difference {wrap180(e_prev - e_start):+.1f}")
finally:
    s.write(b"S\r")
    time.sleep(0.3)
    ask("$SET enc_check 1", wait=1.5)
    ask("$MOTORS OFF")
    print("   final:", ask("$STAT", quiet=True))
    s.close()
