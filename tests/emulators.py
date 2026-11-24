"""Byte-level radio emulators used to test the CAT drivers without hardware."""

from __future__ import annotations

from hertzmes.rig.transport import Transport


class EmuTransport(Transport):
    """Connects a driver to an emulator. Wrong baud/stop bits -> the radio stays silent."""

    def __init__(self, emu, baud=None):
        self.emu = emu
        self.baud = baud if baud is not None else emu.baud
        self.stopbits = getattr(emu, "stopbits", 1)
        self.rx = b""
        self._pending = b""
        self.lines = {"rts": False, "dtr": False}
        self.closed = False

    def write(self, data):
        if self.baud == self.emu.baud:
            self.rx += self.emu.feed(data)

    def read_some(self, timeout):
        data, self.rx = self.rx, b""
        return data

    def read_window(self, duration):
        return super().read_window(0.001)

    def read_until(self, term, timeout):
        return super().read_until(term, 0.001)

    def read_exact(self, n, timeout):
        return super().read_exact(n, 0.001)

    def flush_input(self):
        self.rx = b""
        self._pending = b""

    def configure(self, baud, stopbits=1):
        self.baud, self.stopbits = baud, stopbits
        self.flush_input()

    def set_line(self, line, on):
        self.lines[line] = on

    def close(self):
        self.closed = True


class KenwoodEmu:
    def __init__(self, id_code="021", baud=115200, elecraft=False):
        self.id_code, self.baud, self.elecraft = id_code, baud, elecraft
        self.freq, self.mode, self.da, self.tx = 14_074_000, "2", "0", "0"
        self.freq_b, self.fr, self.ft = 14_200_000, "0", "0"       # VFO B; which VFO receives, which transmits
        self.log = []

    @property
    def split(self):
        return "1" if self.ft != self.fr else "0"

    def feed(self, data):
        out = b""
        for cmd in data.decode("latin1").split(";")[:-1]:
            self.log.append(cmd)
            out += self.handle(cmd).encode()
        return out

    def handle(self, c):
        if c == "ID":
            return f"ID{self.id_code};"
        if c == "IF":
            # freq(11) step(5) rit(6) rit/xit(2) bank(1) ch(2) tx(1) mode(1) vfo(1) scan(1) split(1) tone(3) shift(1)
            return f"IF{self.freq:011d}     +000000000{self.tx}{self.mode}{self.fr}0{self.split}000 ;"
        if c == "FA":
            return f"FA{self.freq:011d};"
        if c == "FB":
            return f"FB{self.freq_b:011d};"
        if c in ("FR", "FT"):
            return f"{c}{self.fr if c == 'FR' else self.ft};"
        if c in ("FR0", "FR1", "FT0", "FT1"):
            setattr(self, c[:2].lower(), c[2])
            return ""
        if c.startswith("FA") and len(c) == 13 and c[2:].isdigit():
            self.freq = int(c[2:])
            return ""
        if c == "MD":
            return f"MD{self.mode};"
        if c.startswith("MD") and len(c) == 3:
            self.mode = c[2]
            return ""
        if c == "DA" and not self.elecraft:
            return f"DA{self.da};"
        if c in ("DA0", "DA1") and not self.elecraft:
            self.da = c[2]
            return ""
        if c in ("TX", "TX0", "TX1"):
            self.tx = "1"
            return ""
        if c == "RX":
            self.tx = "0"
            return ""
        if c.startswith("KS") and len(c) == 5 and c[2:].isdigit():      # keyer speed (QMX)
            self.wpm = int(c[2:])
            return ""
        if c.startswith("KY "):                                          # send this text in Morse (QMX)
            self.keyed = getattr(self, "keyed", []) + [c[3:]]
            return ""
        if c == "SM0" and not self.elecraft:
            return "SM00015;"
        if c == "SM" and self.elecraft:
            return "SM0009;"
        return "?;"


class YaesuEmu:
    def __init__(self, id_code="0670", baud=38400, digits=9):
        self.id_code, self.baud, self.digits = id_code, baud, digits
        self.freq, self.mode, self.tx = 7_074_000, "C", "0"
        self.meters = {"4": 0, "5": 120, "6": 10}          # ALC, power, SWR as the radio's RM command gives them
        self.memory, self.played, self.wpm, self.break_in = {}, [], 0, "0"
        self.log = []

    def feed(self, data):
        out = b""
        for cmd in data.decode("latin1").split(";")[:-1]:
            self.log.append(cmd)
            out += self.handle(cmd).encode()
        return out

    def handle(self, c):
        if c == "ID":
            return f"ID{self.id_code};"
        if c == "FA":
            return f"FA{self.freq:0{self.digits}d};"
        if c.startswith("FA") and len(c) == 2 + self.digits and c[2:].isdigit():
            self.freq = int(c[2:])
            return ""
        if c == "MD0":
            return f"MD0{self.mode};"
        if c.startswith("MD0") and len(c) == 4:
            self.mode = c[3]
            return ""
        if c == "TX":
            return f"TX{self.tx};"
        if c in ("TX0", "TX1"):
            self.tx = c[2]
            return ""
        if c == "SM0":
            return "SM0130;"
        if c in ("RM4", "RM5", "RM6"):
            return f"{c}{self.meters[c[2]]:03d};"
        if c.startswith("KS") and len(c) == 5 and c[2:].isdigit():
            self.wpm = int(c[2:])
            return ""
        if c in ("BI0", "BI1"):
            self.break_in = c[2]
            return ""
        if c.startswith("KM") and len(c) > 3 and c[2] in "12345" and len(c) - 3 <= 50:
            self.memory[c[2]] = c[3:]
            return ""
        if c == "KY6":
            self.played.append(self.memory.get("1", ""))
            return ""
        return "?;"


class IcomEmu:
    def __init__(self, addr=0x94, baud=115200, echo=True, data_mode=True):
        self.addr, self.baud, self.echo, self.data_mode = addr, baud, echo, data_mode
        self.freq, self.mode, self.data, self.tx = 14_074_000, 0x01, 0, 0
        self.split = 0
        self.log = []

    def feed(self, data):
        out = data if self.echo else b""
        for chunk in data.split(b"\xfd")[:-1]:
            i = chunk.rfind(b"\xfe\xfe")
            if i < 0:
                continue
            body = chunk[i + 2:]
            if len(body) < 3 or body[0] not in (self.addr, 0x00):
                continue
            self.log.append(body[2:].hex())
            reply = self.handle(body[2:])
            if reply is not None:                # None: the radio says nothing at all
                out += b"\xfe\xfe" + bytes([body[1], self.addr]) + reply + b"\xfd"
        return out

    def handle(self, p):
        cmd, arg = p[0], p[1:]
        if cmd == 0x19 and arg == b"\x00":
            return b"\x19\x00" + bytes([self.addr])
        if cmd == 0x0F and self.data_mode:       # split: newer radios only
            if not arg:
                return bytes([0x0F, self.split])
            self.split = arg[0]
            return b"\xfb"
        if cmd == 0x03:
            return b"\x03" + bytes.fromhex(f"{self.freq:010d}")[::-1]
        if cmd == 0x05 and len(arg) == 5:
            self.freq = int(arg[::-1].hex())
            return b"\xfb"
        if cmd == 0x04:
            return bytes([0x04, self.mode, 0x01])
        if cmd == 0x06 and arg:
            self.mode = arg[0]
            return b"\xfb"
        if cmd == 0x1A and arg[:1] == b"\x06" and self.data_mode:
            if len(arg) == 1:
                return bytes([0x1A, 0x06, self.data, 0x01 if self.data else 0x00])
            self.data = arg[1]
            return b"\xfb"
        if cmd == 0x1C and arg[:1] == b"\x00":
            if len(arg) == 1:
                return bytes([0x1C, 0x00, self.tx])
            self.tx = arg[1]
            return b"\xfb"
        if cmd == 0x15 and arg == b"\x02":
            return b"\x15\x02\x01\x20"
        return b"\xfa"


class X6100Emu(IcomEmu):
    """Xiegu X6100, as a real one answered on 2026-11-21 (firmware banner "IU1WXY firmware 0.2"):
    no echo, CI-V address A4h at 19200 baud, and the differences from an Icom noted below."""

    def __init__(self):
        super().__init__(0xA4, baud=19200, echo=False)
        self.freq, self.filter, self.data = 28_348_300, 1, 1

    def handle(self, p):
        cmd, arg = p[0], p[1:]
        if cmd == 0x04:
            return bytes([0x04, self.mode, self.filter])
        if cmd == 0x06:
            if len(arg) < 2:
                return None                      # set mode without a filter: ignored, no reply
            self.mode = {0x04: 0x00, 0x08: 0x00, 0x06: 0x05}.get(arg[0], arg[0])    # no RTTY: LSB
            self.filter = arg[1]
            return b"\xfb"
        if cmd == 0x1A and arg[:1] == b"\x06":
            if len(arg) == 1:
                return bytes([0x1A, 0x06, self.data, self.filter])
            if len(arg) < 3:
                return None
            self.data = arg[1]
            if arg[2]:
                self.filter = arg[2]             # the second byte selects the filter
            return b"\xfb"
        if cmd == 0x15 and arg == b"\x02":
            return b"\x15\x02\x02\x42" if self.tx else b"\x15\x02\x00\x13"
        if cmd == 0x25 and arg == b"\x01":               # the VFO not in use: 7.050000 MHz on the real radio
            return b"\x25\x01" + bytes.fromhex("0000050700")
        return super().handle(p)


class Ft817Emu:
    stopbits = 2

    def __init__(self, baud=9600):
        self.baud = baud
        self.freq, self.mode, self.tx = 145_500_000, 0x08, False

    def feed(self, data):
        if len(data) != 5:           # partial commands time out inside the real radio
            return b""
        op = data[4]
        if op == 0x03:
            return bytes.fromhex(f"{self.freq // 10:08d}") + bytes([self.mode])
        if op == 0x01:
            self.freq = int(data[:4].hex()) * 10
            return b"\x00"
        if op == 0x07:
            self.mode = data[0]
            return b"\x00"
        if op == 0x08:
            self.tx = True
            return b"\x00"
        if op == 0x88:
            self.tx = False
            return b"\x00"
        if op == 0xF7:
            return bytes([0x05 if self.tx else 0xFF])
        if op == 0xE7:
            return b"\x07"
        return b""


class RigctldEmu:
    baud = 0

    def __init__(self):
        self.freq, self.mode, self.tx = 432_100_000, "USB", 0

    def feed(self, data):
        out = ""
        for line in data.decode().splitlines():
            c, _, arg = line.partition(" ")
            if c == "f":
                out += f"{self.freq}\n"
            elif c == "F":
                self.freq = int(arg)
                out += "RPRT 0\n"
            elif c == "m":
                out += f"{self.mode}\n2400\n"
            elif c == "M":
                self.mode = arg.split()[0]
                out += "RPRT 0\n"
            elif c == "t":
                out += f"{self.tx}\n"
            elif c == "T":
                self.tx = int(arg)
                out += "RPRT 0\n"
            elif line == "l STRENGTH":
                out += "-12\n"
            else:
                out += "RPRT -1\n"
        return out.encode()
