"""A stand-in for Hamlib's rigctld program, for tests and screen checks.

Started the way Hertzmes starts the real one:  fake_rigctld.py -m 1021 -r COM98 -s 4800 ... -T 127.0.0.1 -t PORT
It answers the handful of rigctld's commands that Hertzmes uses and pretends to be one radio.
If FAKE_RIGCTLD_LOG names a file, its command line and every command it is sent are written
there, one JSON object a line. Rig number 9999 "fails to start", as rigctld does for a radio
it cannot reach; -V prints a version and stops."""
import json
import os
import socket
import sys

args = sys.argv[1:]
log_path = os.environ.get("FAKE_RIGCTLD_LOG", "")


def note(obj) -> None:
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")


def option(name: str, default: str = "") -> str:
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


if "-V" in args:
    print("rigctld Hamlib 4.6.2 (stand-in for tests)")
    sys.exit(0)
note({"argv": args})
if option("-m") == "9999":
    sys.stderr.write("rig_open: error = IO error\nfake: the radio on %s does not answer\n" % option("-r", "?"))
    sys.exit(2)

state = {"freq": 7074000, "mode": "USB", "ptt": 0, "split": 0, "tx": 7074000}
srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind((option("-T", "127.0.0.1"), int(option("-t", "4532"))))
srv.listen(2)


def answer(line: str) -> str:
    note({"cmd": line})
    parts = line.split()
    if not parts:
        return ""
    c = parts[0]
    if c == "f":
        return f"{state['freq']}\n"
    if c == "F" and len(parts) > 1:
        state["freq"] = int(float(parts[1]))
        return "RPRT 0\n"
    if c == "m":
        return f"{state['mode']}\n2400\n"
    if c == "M" and len(parts) > 1:
        state["mode"] = parts[1]
        return "RPRT 0\n"
    if c == "t":
        return f"{state['ptt']}\n"
    if c == "T" and len(parts) > 1:
        state["ptt"] = int(parts[1])
        return "RPRT 0\n"
    if c == "l":
        return "-24\n"
    if c == "S":
        state["split"] = int(parts[1])
        return "RPRT 0\n"
    if c == "I" and len(parts) > 1:
        state["tx"] = int(float(parts[1]))
        return "RPRT 0\n"
    return "RPRT -11\n"


while True:
    try:
        conn, _ = srv.accept()
    except OSError:
        break
    buf = b""
    with conn:
        while True:
            try:
                data = conn.recv(4096)
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    conn.sendall(answer(line.decode("ascii", "replace").strip()).encode("ascii"))
                except OSError:
                    break
