"""ASCII ';'-terminated CAT: Kenwood, Elecraft and Yaesu "new CAT"."""

from __future__ import annotations

from .base import Mode, RigError, RigState, TransportRig, s_from_scale

TIMEOUT = 0.6


class _AsciiRig(TransportRig):
    def _send(self, cmd: str) -> None:
        self.t.write((cmd + ";").encode("ascii"))

    def _query(self, cmd: str, prefix: str | None = None) -> str:
        """Send cmd and return the payload of the reply that starts with prefix."""
        prefix = prefix or cmd
        self.t.flush_input()
        self._send(cmd)
        for _ in range(6):   # tolerate unsolicited auto-information frames
            raw = self.t.read_until(b";", self._wait(TIMEOUT))
            if not raw.endswith(b";"):
                break
            s = raw[:-1].decode("ascii", "replace").strip("\r\n\x00 ")
            if s.startswith(prefix):
                return s[len(prefix):]
            if s in ("?", "E", "O"):
                raise RigError(f"radio rejected '{cmd};'")
        raise RigError(f"no reply to '{cmd};' (check port, baud rate and radio CAT settings)")


# --------------------------------------------------------------------------
# Kenwood / Elecraft
# --------------------------------------------------------------------------
_KW_MODES = {"1": Mode.LSB, "2": Mode.USB, "3": Mode.CW, "4": Mode.FM, "5": Mode.AM,
             "6": Mode.RTTY, "7": Mode.CWR, "9": Mode.RTTYR}
_EL_MODES = dict(_KW_MODES, **{"6": Mode.DATA_U, "9": Mode.DATA_L})
_DATA_BASE = {Mode.DATA_U: Mode.USB, Mode.DATA_L: Mode.LSB, Mode.DATA_FM: Mode.FM}
_DATA_OF = {v: k for k, v in _DATA_BASE.items()}


class KenwoodRig(_AsciiRig):
    def __init__(self, open_transport, model=None):
        super().__init__(open_transport, model)
        self.elecraft = bool(model and model.protocol == "elecraft")
        # Elecraft and QRP Labs (QMX, QDX) use mode 6 / 9 for digital, not for FSK RTTY
        self.digi6 = bool(model and model.protocol in ("elecraft", "qrplabs"))
        self.has_da = bool(model and model.data_mode and not self.digi6)
        self._modes = _EL_MODES if self.digi6 else _KW_MODES
        self._codes = {v: k for k, v in self._modes.items()}
        self._mode: Mode | None = None
        self._smeter_ok = True
        self._txf_ok = True
        self._split = False
        self.qrplabs =bool(model and model.protocol == "qrplabs")
        # a real QMX was seen to report "transmitting" in its IF reply while keyed
        self.ptt_readback = self.qrplabs

    def poll(self) -> RigState:
        r = self._query("IF")
        if len(r) < 28 or not r[:11].isdigit():
            raise RigError(f"unexpected IF reply: {r!r}")
        st = RigState(freq=int(r[:11]), ptt=r[26] == "1", mode=self._modes.get(r[27]),
                      split=r[30:31] == "1")
        self._split = st.split
        if st.split and self._txf_ok:            # where will it transmit? (FT names the transmit VFO)
            try:
                vfo = "FB" if self._query("FT")[:1] == "1" else "FA"
                st.tx_freq = int(self._query(vfo)[:11])
            except (RigError, ValueError):
                self._txf_ok = False
        if self.has_da and st.mode in _DATA_OF:
            try:
                if self._query("DA")[:1] == "1":
                    st.mode = _DATA_OF[st.mode]
            except RigError:
                self.has_da = False
        self._mode = st.mode
        if not st.ptt and self._smeter_ok:
            try:
                if self.elecraft:
                    st.smeter = s_from_scale(int(self._query("SM")[:4]), 9, 21)
                else:
                    st.smeter = s_from_scale(int(self._query("SM0")[:4]), 15, 30)
            except (RigError, ValueError):
                self._smeter_ok = False
        return st

    def set_freq(self, hz: int) -> None:
        self._send(f"FA{hz:011d}")

    def set_mode(self, mode: Mode) -> None:
        if self.digi6:
            code = self._codes.get(Mode.FM if mode == Mode.DATA_FM else mode)
            if code is None:
                raise RigError(f"{mode.value} not supported")
            self._send("MD" + code)
        else:
            base = _DATA_BASE.get(mode, mode)
            code = self._codes.get(base)
            if code is None:
                raise RigError(f"{mode.value} not supported")
            self._send("MD" + code)
            if self.has_da:
                self._send("DA1" if mode in _DATA_BASE else "DA0")
        self._mode = mode

    def set_ptt(self, on: bool) -> None:
        if not on:
            self._send("RX")
        elif self.has_da and self._mode in _DATA_BASE:
            self._send("TX1")    # transmit audio from the rear/USB data input
        else:
            self._send("TX")

    tx_tune = True

    def set_tx_freq(self, hz: int) -> None:
        """VFO B is the transmit one. Not tried on a radio (the QMX has no satellite band)."""
        self._send(f"FB{hz:011d}")
        if not self._split:
            self._send("SP1" if self.qrplabs else "FT1")
            self._split = True

    # ---- real Morse from the radio's own keyer (QRP Labs) -------------------------------------
    # QMX CAT manual (firmware 1.04): "KY" followed by a space, the text, and ";" sends the text
    # at once; its buffer holds 80 characters. "KS" sets the keyer speed in words a minute.
    # NOT TRIED ON THE RADIO from this program yet.
    CW_MAX = 78

    @property
    def keys_cw(self) -> bool:
        return self.qrplabs

    def send_cw(self, text: str, wpm: int) -> None:
        if not self.qrplabs:
            raise RigError("this radio cannot be keyed for Morse from here")
        text = " ".join(text.upper().replace(";", " ").split())
        if not text:
            return
        if len(text) > self.CW_MAX:
            raise RigError(f"too long for the radio's keyer in one go ({len(text)} characters; {self.CW_MAX} is "
                           "the most): send it in two parts")
        if self._mode not in (Mode.CW, Mode.CWR):
            raise RigError("put the radio in CW mode first: it keys real Morse only there")
        self._send(f"KS{max(5, min(60, int(wpm))):03d}")
        self._send("KY " + text)

    def stop_cw(self) -> None:
        if self.qrplabs:
            self._send("RX")                     # the documented way back to receive; whether it empties the keyer's
                                                 # buffer has not been seen on the radio

    def split_off(self) -> None:
        self._split = False
        if self.qrplabs:
            self._send("SP0")    # checked on a real QMX: SP0 puts receive and transmit both on VFO A
        else:
            # Kenwood and Elecraft: transmit on whichever VFO is receiving
            self._send("FT" + (self._query("FR")[:1] or "0"))


# --------------------------------------------------------------------------
# Yaesu new CAT
# --------------------------------------------------------------------------
_YA_MODES = {"1": Mode.LSB, "2": Mode.USB, "3": Mode.CW, "4": Mode.FM, "5": Mode.AM,
             "6": Mode.RTTY, "7": Mode.CWR, "8": Mode.DATA_L, "9": Mode.RTTYR,
             "A": Mode.DATA_FM, "B": Mode.FM, "C": Mode.DATA_U, "D": Mode.AM}
_YA_CODES = {Mode.LSB: "1", Mode.USB: "2", Mode.CW: "3", Mode.FM: "4", Mode.AM: "5",
             Mode.RTTY: "6", Mode.CWR: "7", Mode.DATA_L: "8", Mode.RTTYR: "9",
             Mode.DATA_FM: "A", Mode.DATA_U: "C"}


class YaesuRig(_AsciiRig):
    # FT-891 CAT Operation Reference Book (read 2026-11-23): RM4 / RM5 / RM6 read the ALC, power and
    # SWR meters as 000 to 255; KS sets the keyer speed; KM1 loads keyer text memory 1 (50 characters);
    # KY6 plays it; BI1 is break-in on. That KY6 (rather than KY1) plays what KM1 loaded is how Hamlib
    # does it, FROM MEMORY: the manual's own table could not be read clearly. NOT TRIED ON A RADIO.
    keys_cw = True
    CW_MAX = 50

    def __init__(self, open_transport, model=None):
        super().__init__(open_transport, model)
        self._fa_width = 0       # 8 or 9 digits depending on model; learned from the radio
        self._smeter_ok = True
        self._meters_ok = True
        self._mode: Mode | None = None

    def poll(self) -> RigState:
        fa = self._query("FA")
        if not fa.isdigit():
            raise RigError(f"unexpected FA reply: {fa!r}")
        self._fa_width = len(fa)
        st = RigState(freq=int(fa))
        st.mode = self._mode = _YA_MODES.get(self._query("MD0")[:1])
        st.ptt = self._query("TX")[:1] in ("1", "2")
        if st.ptt and self._meters_ok:           # while transmitting: what the radio's own meters say
            try:
                st.extra = {"alc": int(self._query("RM4")[:3]), "power": int(self._query("RM5")[:3]),
                            "swr": int(self._query("RM6")[:3])}
            except (RigError, ValueError):
                self._meters_ok = False          # an older model without them: carry on without
        if not st.ptt and self._smeter_ok:
            try:
                st.smeter = s_from_scale(int(self._query("SM0")[:3]), 130, 255)
            except (RigError, ValueError):
                self._smeter_ok = False
        return st

    def set_freq(self, hz: int) -> None:
        if not self._fa_width:
            self._fa_width = len(self._query("FA"))
        text = f"{hz:0{self._fa_width}d}"
        if len(text) != self._fa_width:
            raise RigError("frequency out of range for this radio")
        self._send("FA" + text)

    def set_mode(self, mode: Mode) -> None:
        self._send("MD0" + _YA_CODES[mode])

    def set_ptt(self, on: bool) -> None:
        self._send("TX1" if on else "TX0")

    def send_cw(self, text: str, wpm: int) -> None:
        text = " ".join(text.upper().replace(";", " ").split())
        if not text:
            return
        if len(text) > self.CW_MAX:
            raise RigError(f"too long for the radio's keyer memory ({len(text)} characters; {self.CW_MAX} is the "
                           "most): send it in two parts")
        if self._mode not in (Mode.CW, Mode.CWR):
            raise RigError("put the radio in CW mode first: it keys real Morse only there")
        self._send(f"KS{max(4, min(60, int(wpm))):03d}")
        self._send("BI1")                        # break-in on, or the keyer plays to the sidetone only
        self._send("KM1" + text)
        self._send("KY6")

    def stop_cw(self) -> None:
        self._send("TX0")
        self._send("BI0")                        # break-in off silences a memory that is still playing
