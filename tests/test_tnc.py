"""VARA / ARDOP link tests against small local stand-ins for the modem programs.

The stand-ins follow the modems' documented host interfaces as understood when
this was written; they are not the real programs.
"""

import socket
import threading
import time

import pytest

from hertzmes.tnc import ArdopTnc, TncError, VaraTnc


class FakeModem:
    """Listens on two ports like a sound-card modem's TNC interface."""

    def __init__(self, kind: str, answer: bool = True):
        self.kind, self.answer = kind, answer
        self.cmd_srv = socket.create_server(("127.0.0.1", 0))
        self.data_srv = socket.create_server(("127.0.0.1", 0))
        self.cmd_port = self.cmd_srv.getsockname()[1]
        self.data_port = self.data_srv.getsockname()[1]
        self.commands: list[str] = []
        self.received = b""
        self.cmd = self.data = None
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str):
        self.cmd.sendall(text.encode() + b"\r")

    def send_data(self, payload: bytes):
        if self.kind == "ardop":
            self.data.sendall((len(payload) + 3).to_bytes(2, "big") + b"ARQ" + payload)
        else:
            self.data.sendall(payload)

    def _run(self):
        self.cmd, _ = self.cmd_srv.accept()
        self.data, _ = self.data_srv.accept()
        threading.Thread(target=self._data_loop, daemon=True).start()
        buf = b""
        while not self._stop:
            try:
                chunk = self.cmd.recv(1024)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while b"\r" in buf:
                line, buf = buf.split(b"\r", 1)
                text = line.decode()
                self.commands.append(text)
                self._react(text)

    def _react(self, text: str):
        on, off = ("PTT ON", "PTT OFF") if self.kind == "vara" else ("PTT TRUE", "PTT FALSE")
        if text.startswith(("CONNECT ", "ARQCALL ")):
            self.say(on)
            time.sleep(0.05)
            self.say(off)
            if self.answer:
                w = text.split()
                self.say(f"CONNECTED {w[1]} {w[2]} 2300" if self.kind == "vara"
                         else f"CONNECTED {w[1]} 500")
        elif text == "DISCONNECT":
            self.say("DISCONNECTED")
        elif text == "ABORT":
            self.say(off)
        elif self.kind == "vara":
            self.say("OK")

    def _data_loop(self):
        while not self._stop:
            try:
                chunk = self.data.recv(4096)
            except OSError:
                return
            if not chunk:
                return
            self.received += chunk

    def close(self):
        self._stop = True
        for s in (self.cmd, self.data, self.cmd_srv, self.data_srv):
            try:
                s and s.close()
            except OSError:
                pass


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_vara_link():
    modem = FakeModem("vara")
    ptt, events = [], []
    tnc = VaraTnc(cmd_port=modem.cmd_port, data_port=modem.data_port, bandwidth="500",
                  on_ptt=ptt.append, on_event=events.append)
    try:
        tnc.open()
        tnc.connect("n0call", "w1aw-10", timeout=3)
        assert modem.commands[:5] == ["MYCALL N0CALL", "LISTEN OFF", "COMPRESSION OFF", "BW500",
                                      "CONNECT N0CALL W1AW-10"]
        assert ptt == [True, False]                      # modem keyed the radio through us
        assert tnc.peer == "W1AW-10" and "Connected to W1AW-10" in events
        tnc.write(b"[Hertzmes]\r")
        assert wait(lambda: modem.received == b"[Hertzmes]\r")
        modem.send_data(b"[WL2K-5.0-B2FWIHJM$]\r")
        got = b""
        while b"\r" not in got:
            got += tnc.read_some(1.0)
        assert got == b"[WL2K-5.0-B2FWIHJM$]\r"
        assert tnc.read_some(0.05) == b""                # quiet link is not an error
        modem.say("PTT ON")
        assert wait(lambda: ptt[-1] is True)
    finally:
        tnc.close()
    assert "DISCONNECT" in modem.commands
    assert ptt[-1] is False                              # closing always unkeys
    modem.close()


def test_vara_remote_disconnect_and_no_answer():
    modem = FakeModem("vara")
    tnc = VaraTnc(cmd_port=modem.cmd_port, data_port=modem.data_port)
    try:
        tnc.open()
        tnc.connect("N0CALL", "W1AW", timeout=3)
        modem.say("DISCONNECTED")
        with pytest.raises(TncError):
            for _ in range(20):
                tnc.read_some(0.1)
        with pytest.raises(TncError):
            tnc.write(b"x")
    finally:
        tnc.close()
        modem.close()

    silent = FakeModem("vara", answer=False)
    ptt = []
    tnc = VaraTnc(cmd_port=silent.cmd_port, data_port=silent.data_port, on_ptt=ptt.append)
    try:
        tnc.open()
        with pytest.raises(TncError, match="no answer"):
            tnc.connect("N0CALL", "W1AW", timeout=0.6)
        assert wait(lambda: "ABORT" in silent.commands)
        assert ptt[-1] is False
        cancelled = {"now": False}
        threading.Timer(0.2, lambda: cancelled.update(now=True)).start()
        with pytest.raises(TncError, match="cancelled"):
            tnc.connect("N0CALL", "W1AW", timeout=30, cancel=lambda: cancelled["now"])
    finally:
        tnc.close()
        silent.close()


def test_modem_not_running():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    tnc = VaraTnc(cmd_port=port, data_port=port)
    with pytest.raises(TncError, match="is it running"):
        tnc.open()


def test_ardop_link_and_framing():
    modem = FakeModem("ardop")
    ptt = []
    tnc = ArdopTnc(cmd_port=modem.cmd_port, data_port=modem.data_port, grid="FN31",
                   on_ptt=ptt.append)
    try:
        tnc.open()
        tnc.connect("N0CALL", "W1AW", timeout=3)
        assert "ARQCALL W1AW 10" in modem.commands and "GRIDSQUARE FN31" in modem.commands
        assert ptt == [True, False] and tnc.peer == "W1AW"
        tnc.write(b"hello")
        assert wait(lambda: modem.received == b"\x00\x05hello")
        # an ID frame is skipped, and a payload split across TCP segments is reassembled
        modem.data.sendall(b"\x00\x08IDFW1AW ")
        frame = (3 + 10).to_bytes(2, "big") + b"ARQ" + b"0123456789"
        modem.data.sendall(frame[:6])
        time.sleep(0.1)
        modem.data.sendall(frame[6:])
        got = b""
        for _ in range(20):
            got += tnc.read_some(0.2)
            if len(got) >= 10:
                break
        assert got == b"0123456789"
    finally:
        tnc.close()
        modem.close()
