"""A pretend Kenwood TM-V71A, for the tests and the screen checks (a preset whose port is
"SIM" connects to it). It answers the commands in kenwood_tmv71.py the way the references
say the radio does, and, like the user's radio, it has been opened up: it will transmit
wherever it is tuned. Every transmission is written down in `sent`, so a test can show that
none ever left the amateur bands.
"""

from __future__ import annotations

from .base import RigError
from .kenwood_tmv71 import FO_FIELDS, STEPS, A, B
from .transport import Transport

# what each side of the real radio covers, Hz (from its manual, as remembered)
COVER = (((118_000_000, 524_000_000),),
         ((136_000_000, 524_000_000), (800_000_000, 1_300_000_000)))


class TmV71Sim:
    def __init__(self, baud: int = 57600, ident: str = "TM-V71"):
        self.baud, self.ident = baud, ident
        # band, frequency, step, shift, reverse, tone, ctcss, dcs, tone no, ctcss no, dcs no, offset, mode
        self.fo = [[0, 146_520_000, 0, 0, 0, 0, 0, 0, 8, 8, 0, 600_000, 0],
                   [1, 446_000_000, 0, 0, 0, 0, 0, 0, 8, 8, 0, 5_000_000, 0]]
        self.vm = [0, 0]                # 0 VFO, 1 memory, 2 call
        self.ctrl, self.ptt = A, A
        self.data_band = A              # menu 517 as MU gives it: 0 A, 1 B, 2 TX A / RX B, 3 TX B / RX A
        self.data_speed = 0             # menu 518: 0 = 1200, 1 = 9600
        self.menu = True                # False: a radio that does not understand MU
        self.power = [0, 0]
        self.single = 0                 # DL
        self.busy = [0, 0]
        self.tx = False                 # keyed by the TX command
        self.data_tx = False            # keyed through the DATA socket
        self.silent = False             # the cable has come out: nothing is answered
        self.rx_answer = "RX"           # what it says to RX
        self._part = ""
        self.memories: dict[int, list] = {}     # channel -> the sixteen fields it was written with
        self.names: dict[int, str] = {}
        self.log: list[str] = []        # every line received
        self.sent: list[tuple] = []     # (how, Hz) of every transmission started
        self.moved: list[tuple] = []    # (band, Hz) of every frequency change

    # ---- what it would transmit on ----------------------------------------------------
    def tx_freq(self, band: int) -> int:
        f = self.fo[band]
        return f[1] + (f[11] if f[3] == 1 else -f[11] if f[3] == 2 else 0)

    def data_ptt(self, on: bool) -> None:
        if on and not self.data_tx:
            self.sent.append(("data", self.tx_freq(self.data_tx_band)))
        self.data_tx = on

    @property
    def data_tx_band(self) -> int:
        return (A, B, A, B)[self.data_band]

    # ---- the serial side -----------------------------------------------------------------
    def feed(self, data: bytes) -> bytes:
        out = b""
        lines = (self._part + data.decode("latin1")).split("\r")
        self._part = lines[-1]                   # the start of a line whose end has not come yet
        for line in lines[:-1]:
            self.log.append(line)
            if not self.silent:
                out += self.handle(line).encode("ascii") + b"\r"
        return out

    def handle(self, line: str) -> str:
        head, _, rest = line.partition(" ")
        args = [a.strip() for a in rest.split(",")] if rest else []
        try:
            known = head in ("ID", "TY", "FO", "VM", "BC", "TX", "RX", "BY", "PC", "DL", "ME", "MN", "MU")
            return getattr(self, "_" + head.lower())(args) if known else "?"
        except (ValueError, IndexError):
            return "?"

    @staticmethod
    def _band(text: str) -> int:
        b = int(text)
        if b not in (A, B):
            raise ValueError
        return b

    def _id(self, a):
        return "?" if a else f"ID {self.ident}"

    def _ty(self, a):
        return "?" if a else "TY K,0,0,1,0"

    def _fo(self, a):
        if len(a) == 1:
            f = self.fo[self._band(a[0])]
            return ("FO %d,%010d,%X,%d,%d,%d,%d,%d,%02d,%02d,%03d,%08d,%d" % tuple(f))
        if len(a) != FO_FIELDS:
            return "?"
        widths = (1, 10, 1, 1, 1, 1, 1, 1, 2, 2, 3, 8, 1)
        if any(len(x) != w for x, w in zip(a, widths)):
            return "?"
        b = self._band(a[0])
        v = [b, int(a[1]), int(a[2], 16)] + [int(x) for x in a[3:]]
        if v[2] >= len(STEPS) or v[3] > 2 or any(x > 1 for x in v[4:8]) or v[8] > 41 or v[9] > 41 or v[12] > 2:
            return "?"
        if self.vm[b] != 0 or (self.tx and b == self.ptt):
            return "N"                           # not in VFO mode, or transmitting on it
        if not any(lo <= v[1] <= hi for lo, hi in COVER[b]) or v[1] % STEPS[v[2]]:
            return "N"                           # outside what this side covers, or off the step
        if v[1] != self.fo[b][1]:
            self.moved.append((b, v[1]))
        self.fo[b] = v
        return "FO " + ",".join(a)

    def _me(self, a):
        if len(a) == 1 and len(a[0]) == 3:
            ch = int(a[0])
            return "ME " + ",".join(self.memories[ch]) if ch in self.memories else "N"
        if len(a) == 2 and len(a[0]) == 3 and a[1] == "C":       # clear (as the real radio answered, 2026-12-20)
            ch = int(a[0])
            self.names.pop(ch, None)
            return f"ME {a[0]}" if self.memories.pop(ch, None) is not None else "N"
        widths = (3, 10, 1, 1, 1, 1, 1, 1, 2, 2, 3, 8, 1, 10, 1, 1)
        if len(a) != 16 or any(len(x) != w for x, w in zip(a, widths)):
            return "?"
        ch, freq = int(a[0]), int(a[1])
        if not any(lo <= freq <= hi for band in COVER for lo, hi in band) or int(a[3]) > 2 or int(a[8]) > 41:
            return "N"
        if freq % STEPS[int(a[2], 16)] or int(a[13]):            # off the step, or an odd split: the real radio refused
            return "N"
        self.memories[ch] = list(a[:14]) + ["0", a[15]]          # (the transmit step comes back 0)
        return "ME"

    def _mn(self, a):
        if len(a) == 1 and len(a[0]) == 3:
            ch = int(a[0])
            return f"MN {a[0]},{self.names.get(ch, '')}" if ch in self.memories else "N"
        if len(a) != 2 or len(a[0]) != 3 or not a[1]:
            return "?"
        a = [a[0], a[1][:6]]                     # the real radio cuts a longer name
        self.names[int(a[0])] = a[1]
        return "MN " + ",".join(a)

    def _vm(self, a):
        b = self._band(a[0])
        if len(a) == 2:
            mode = int(a[1])
            if mode not in (0, 1, 2, 3):
                return "?"
            self.vm[b] = mode
        elif len(a) != 1:
            return "?"
        return f"VM {b},{self.vm[b]}"

    def _bc(self, a):
        if len(a) == 2:
            ctrl, ptt = self._band(a[0]), self._band(a[1])
            if self.tx:
                return "N"
            self.ctrl, self.ptt = ctrl, ptt
        elif a:
            return "?"
        return f"BC {self.ctrl},{self.ptt}"

    def _tx(self, a):
        if a:
            return "?"
        if not self.tx:
            self.sent.append(("cat", self.tx_freq(self.ptt)))
        self.tx = True
        return f"TX {self.ptt}"                  # as the real radio answered (band B: "TX 1")

    def _mu(self, a):
        if a or not self.menu:
            return "?"                           # (the pretend radio's menu cannot be written)
        f = "1,4,0,1,0,4,1,0,10,0,0,0,0,0,0,2,0,0,0,0,2,0,1,0,0,8,0,0,00,02,14,0D,0C,0E,0,0,0".split(",")
        return "MU " + ",".join(f + [str(self.data_band), str(self.data_speed), "4", "1", "1"])

    def _rx(self, a):
        if a:
            return "?"
        self.tx = False
        return self.rx_answer

    def _by(self, a):
        if len(a) != 1:
            return "?"
        b = self._band(a[0])
        sending = (self.tx and b == self.ptt) or (self.data_tx and b == self.data_tx_band)
        return f"BY {b},{0 if sending else self.busy[b]}"     # a band that is transmitting reads 0

    def _pc(self, a):
        b = self._band(a[0])
        if len(a) == 2:
            level = int(a[1])
            if level not in (0, 1, 2):
                return "?"
            self.power[b] = level
        elif len(a) != 1:
            return "?"
        return f"PC {b},{self.power[b]}"

    def _dl(self, a):
        if len(a) == 1:
            if a[0] not in ("0", "1"):
                return "?"
            self.single = int(a[0])
        elif a:
            return "?"
        return f"DL {self.single}"


class SimPort(Transport):
    """The serial port the pretend radio is on. At the wrong baud rate the radio hears
    nothing; `broken` makes every write fail, as when the USB plug is pulled; its RTS line
    is the DATA socket's PTT, as on a Digirig."""

    def __init__(self, sim: TmV71Sim, baud: int | None = None):
        self.sim = sim
        self.baud = sim.baud if baud is None else baud
        self.rx = b""
        self._pending = b""
        self.lines = {"rts": False, "dtr": False}
        self.broken = False
        self.closed = False

    def write(self, data: bytes) -> None:
        if self.broken:
            raise RigError("serial write failed: the port has gone")
        if self.baud == self.sim.baud:
            self.rx += self.sim.feed(data)

    def read_some(self, timeout: float) -> bytes:
        if self.broken:
            raise RigError("serial read failed: the port has gone")
        data, self.rx = self.rx, b""
        return data

    def read_until(self, term: bytes, timeout: float) -> bytes:
        return super().read_until(term, 0.001)

    def read_window(self, duration: float) -> bytes:
        return super().read_window(0.001)

    def flush_input(self) -> None:
        self.rx = b""
        self._pending = b""

    def configure(self, baud: int, stopbits: int = 1) -> None:
        self.baud = baud
        self.flush_input()

    def set_line(self, line: str, on: bool) -> None:
        self.lines[line] = on
        if line == "rts":
            self.sim.data_ptt(on)

    def close(self) -> None:
        self.set_line("rts", False)
        self.set_line("dtr", False)
        self.closed = True


#: the pretend radio a preset with the port "SIM" is connected to (one per program, so a
#: check can reach in and turn its knobs)
shared = TmV71Sim()


def shared_port(baud: int = 57600) -> SimPort:
    return SimPort(shared, baud)
