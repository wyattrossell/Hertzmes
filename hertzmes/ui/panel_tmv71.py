"""The RIG page's panel for a two-band FM radio (Kenwood TM-V71A): both bands, which one
transmits, what each is doing, and the controls only such a radio has. It takes the place of
the HF band and mode buttons while that radio is connected."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QListWidget, QVBoxLayout, QWidget

from ..rig.kenwood_tmv71 import HAM_TEXT, POWER
from .widgets import FormDialog, button, label, touch_scroll

NAMES = ("A", "B")
PTT_TEXT = {"cat": "MIC", "rts": "DATA", "dtr": "DTR", "cm108": "DATA", "none": "VOX"}
PTT_HELP = {
    "cat": "PTT by CAT: the radio transmits its own microphone. For speech with the radio's microphone.",
    "rts": "PTT through the DATA socket (the sound interface's RTS line): the radio transmits the computer's "
           "sound and mutes its microphone. For digital modes, and for TALK through the computer. It "
           "transmits on the radio's DATA BAND (menu 517).",
}
PTT_HELP["cm108"] = PTT_HELP["rts"].replace("the sound interface's RTS line", "the sound interface's own keying pin")


class EventsDialog(QDialog):
    """The last things done to the radio, newest at the bottom."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.rows = QListWidget()
        self.rows.setFocusPolicy(Qt.NoFocus)
        self.rows.setSelectionMode(QListWidget.NoSelection)
        self.rows.setWordWrap(True)
        touch_scroll(self.rows)
        self.rows.addItems(ctx.events.tail(60) or ["Nothing yet."])
        self.rows.scrollToBottom()
        note = label(f"Every tuning and PTT event, with the time (UTC), is kept in {ctx.events.path}", "note")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label("RADIO EVENTS", "title"))
        lay.addWidget(self.rows, 1)
        lay.addWidget(note)
        lay.addWidget(button("CLOSE", on_click=self.accept))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)
        self.setMinimumHeight(min(420, win.height() - 60) if win else 420)


class TwoBandPanel(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.extra: dict | None = None
        self.band_btns = []
        for b in (0, 1):
            btn = button(f"{NAMES[b]}  --", on_click=lambda _=False, b=b: self._ask_freq(b))
            btn.setMinimumHeight(60)
            self.band_btns.append(btn)
        self.main_btn = button("MAIN: A", on_click=self._swap_main)
        self.tx_btn = button("TX: A", on_click=self._swap_tx)
        self.power_btn = button("PWR: --", on_click=self._power)
        self.ptt_btn = button("PTT: MIC", on_click=self._ptt_method)
        self.dual_btn = button("DUAL", on_click=self._dual)
        self.events_btn = button("EVENTS", on_click=lambda: EventsDialog(self.window(), ctx).exec())
        self.stop_btn = button("STOP TX", "danger", on_click=self._stop)
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(6)
        g.addWidget(self.band_btns[0], 0, 0, 1, 2)
        g.addWidget(self.band_btns[1], 0, 2, 1, 2)
        for i, w in enumerate((self.main_btn, self.tx_btn, self.power_btn, self.ptt_btn)):
            g.addWidget(w, 1, i)
        g.addWidget(self.dual_btn, 2, 0)
        g.addWidget(self.events_btn, 2, 1)
        g.addWidget(self.stop_btn, 2, 2, 1, 2)
        for c in range(4):
            g.setColumnStretch(c, 1)

    # ---- what the radio says ---------------------------------------------------------------
    def show_state(self, st) -> None:
        x = st.extra
        if not x:
            return
        self.extra = x
        tx = x.get("tx", x["ptt"])                # the band the program's keying transmits on
        for b, info in enumerate(x["bands"]):
            if tx == x["rx"]:
                role = "MAIN + TRANSMIT" if b == x["rx"] else "SECOND RECEIVER"
            else:
                role = "RECEIVE" if b == x["rx"] else "TRANSMIT"
            bits = [role]
            if st.ptt and b == tx:
                bits.append("ON AIR")
            elif info["busy"] is not None:
                bits.append("BUSY" if info["busy"] else "quiet")
            data = [w for w, key in (("TX", "data_tx"), ("RX", "data_rx")) if x.get(key) == b]
            if data:                             # the side the sound interface (DATA socket) works on
                bits.append("DATA" if len(data) == 2 else "DATA " + data[0])
            if info["shift"]:
                bits.append(f"{info['shift']}{info['offset'] / 1e6:g}")
            if info["ctcss"]:
                bits.append(f"CT {info['ctcss']:g}")
            elif info["tone"]:
                bits.append(f"TONE {info['tone']:g}")
            if not info["tx_ok"]:
                bits.append("NO TX HERE")
            self.band_btns[b].setText(f"{NAMES[b]}   {info['freq'] / 1e6:.4f} {info['mode']}\n" + "  ·  ".join(bits))
        self.main_btn.setText(f"MAIN: {NAMES[x['rx']]}")
        self.tx_btn.setText(f"TX: {NAMES[tx]}")
        level = x["bands"][tx]["power"]
        self.power_btn.setText(f"PWR: {POWER[level] if level in (0, 1, 2) else '--'}")
        p = self.ctx.rig.preset
        self.ptt_btn.setText(f"PTT: {PTT_TEXT.get(p.ptt, p.ptt) if p else '--'}")
        self.dual_btn.setText("ONE BAND" if x["dual"] is False else "DUAL")

    # ---- controls ----------------------------------------------------------------------------
    def _ask_freq(self, band: int) -> None:
        x = self.extra
        if not x:
            return
        now = x["bands"][band]["freq"]
        v = FormDialog.ask(self.window(), f"BAND {NAMES[band]}: FREQUENCY", [
            ("mhz", "MHz (IT GOES TO THE NEAREST 5 OR 6.25 kHz CHANNEL)", f"{now / 1e6:.4f}", False)], "SET",
            f"Receiving is allowed wherever the radio covers. The program keys the radio only inside {HAM_TEXT}.")
        if v is None:
            return
        try:
            hz = int(round(float(v["mhz"].replace(",", ".")) * 1e6))
            if not 1e6 <= hz <= 2e9:
                raise ValueError
        except ValueError:
            self.ctx.error("A frequency in MHz, such as 146.520.")
            return
        self.ctx.rig.do("set_band_freq", band, hz)

    def _swap_main(self) -> None:
        if not self.extra:
            return
        other = 1 - self.extra["rx"]
        self.ctx.set("tmv71_rx_band", NAMES[other])
        self.ctx.rig.do("set_rx_band", other)
        self.ctx.info(f"Band {NAMES[other]} is now the main receiver (the downlink for satellites); "
                      f"band {NAMES[1 - other]} is the uplink.")

    def _swap_tx(self) -> None:
        x = self.extra
        if not x:
            return
        if x.get("tx", x["ptt"]) != x["ptt"] or (self._data_keyed() and x.get("data_tx") is not None):
            self.ctx.info(f"With PTT: DATA the radio transmits on its DATA band, now band {NAMES[x['tx']]}. "
                          "That is the radio's own menu 517: change it there, or choose PTT: MIC to "
                          "transmit the microphone on either band.")
            return
        self.ctx.rig.do("set_ptt_band", 1 - x["ptt"])

    def _data_keyed(self) -> bool:
        p = self.ctx.rig.preset
        return p is not None and p.ptt in ("rts", "dtr", "cm108")

    def _power(self) -> None:
        x = self.extra
        if not x:
            return
        tx = x.get("tx", x["ptt"])
        level = x["bands"][tx]["power"]
        self.ctx.rig.do("set_power", ((level if level in (0, 1, 2) else 2) + 1) % 3, tx)

    def _ptt_method(self) -> None:
        rig = self.ctx.rig
        if rig.preset is None:
            return
        if rig.state.ptt:
            self.ctx.error("Stop transmitting before changing how the radio is keyed.")
            return
        if rig.preset.ptt != "cat":
            self._line_method = rig.preset.ptt       # how the DATA socket is keyed on this interface
        method = getattr(self, "_line_method", "rts") if rig.preset.ptt == "cat" else "cat"
        stored = self.ctx.presets.get(rig.preset.name)
        for p in {id(rig.preset): rig.preset, id(stored): stored}.values():
            if p is not None:
                p.ptt = method
        self.ctx.presets.save()
        self.ptt_btn.setText(f"PTT: {PTT_TEXT.get(method, method)}")
        self.ctx.info(PTT_HELP.get(method, PTT_HELP["rts"]))

    def _dual(self) -> None:
        if self.extra:
            self.ctx.rig.do("set_dual", self.extra["dual"] is False)

    def _stop(self) -> None:
        self.ctx.speech_ptt(False)
        self.ctx.voice.talk(False)
        self.ctx.rig.stop_tx()
