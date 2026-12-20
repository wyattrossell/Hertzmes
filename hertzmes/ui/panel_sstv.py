"""SSTV panel of the DIGI page: send a picture, watch pictures arrive."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout,
                               QWidget)

from .. import sstv, timesync
from ..rig import Mode
from .widgets import TouchCombo, button, field, label

PICTURES = "Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.webp);;All files (*)"


def to_array(img: QImage) -> np.ndarray:
    """QImage -> uint8 [h, w, 3] RGB."""
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h = img.width(), img.height()
    raw = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.sizeInBytes())
    return raw.reshape(h, img.bytesPerLine())[:, :w * 3].reshape(h, w, 3).copy()


def to_qimage(arr: np.ndarray) -> QImage:
    h, w, _ = arr.shape
    return QImage(np.ascontiguousarray(arr).data, w, h, 3 * w, QImage.Format_RGB888).copy()


def test_card(mode: sstv.Mode) -> QImage:
    """Colour bars and a grey ramp, for when no picture has been loaded."""
    w, h = mode.width, mode.height
    arr = np.zeros((h, w, 3), np.uint8)
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255),
            (255, 0, 0), (0, 0, 255), (20, 20, 20)]
    for i, col in enumerate(bars):
        arr[: h * 2 // 3, i * w // 8:(i + 1) * w // 8] = col
    arr[h * 2 // 3:] = np.linspace(0, 255, w)[None, :, None]
    return to_qimage(arr)


def prepare(source: QImage, mode: sstv.Mode, overlay: str = "", crop: bool = True) -> np.ndarray:
    """Resize a picture to exactly what the mode sends, with smooth resampling so no
    detail is lost that the mode could have carried. crop fills the frame; otherwise the
    whole picture is shown with black bars. overlay is drawn across the top."""
    w, h = mode.width, mode.height
    canvas = QImage(w, h, QImage.Format_RGB888)
    canvas.fill(QColor("#000000"))
    aspect = Qt.KeepAspectRatioByExpanding if crop else Qt.KeepAspectRatio
    scaled = source.scaled(w, h, aspect, Qt.SmoothTransformation)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.drawImage((w - scaled.width()) // 2, (h - scaled.height()) // 2, scaled)
    if overlay:
        font = QFont("Arial")
        font.setBold(True)
        size = 30
        font.setPixelSize(size)
        while size > 12 and QFontMetrics(font).horizontalAdvance(overlay) > w - 16:
            size -= 2
            font.setPixelSize(size)
        # white letters with a dark outline stay readable over any picture, and thick
        # strokes survive the mode's limited horizontal resolution
        path = QPainterPath()
        path.addText(8, size + 4, font, overlay)
        p.setPen(QPen(QColor("#000000"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.fillPath(path, QColor("#ffffff"))
    p.end()
    return to_array(canvas)


class ImageView(QWidget):
    """Shows a picture scaled to fit, keeping its shape."""

    def __init__(self, colors: dict, empty_text: str = ""):
        super().__init__()
        self.colors, self.empty_text = colors, empty_text
        self._img: QImage | None = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(120, 80)         # small enough for the whole panel to fit a 533-pixel-high screen

    def set_image(self, img: QImage | None) -> None:
        self._img = img
        self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(c["panel"]))
        p.setPen(QColor(c["line"]))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if self._img is None:
            p.setPen(QColor(c["dim"]))
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.empty_text)
            return
        iw, ih = self._img.width(), self._img.height()
        scale = min((self.width() - 4) / iw, (self.height() - 4) / ih)
        w, h = iw * scale, ih * scale
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), self._img)


class SstvTune(QDialog):
    """Where to listen for SSTV: the usual frequency of each band, or one typed in for a
    special event. Tapping one tunes the radio and closes the window."""

    def __init__(self, parent, panel):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.panel, self.ctx = panel, panel.ctx
        self.std_btns = {}
        g = QGridLayout()
        g.setSpacing(6)
        for i, (name, hz, mode) in enumerate(sstv.STANDARD):
            b = button(f"{name}   {hz / 1e6:.3f} {mode}", on_click=lambda _=False, e=(name, hz, mode): self._go(*e))
            self.std_btns[name] = b
            g.addWidget(b, i // 2, i % 2)
        special = self.ctx.settings.get("sstv_special") or {}
        self.mhz = QLineEdit(f"{special['hz'] / 1e6:.4f}" if special.get("hz") else "")
        self.mhz.setPlaceholderText("MHz, such as 14.233")
        self.mhz.returnPressed.connect(self._special)
        self.mode = TouchCombo(["USB", "LSB", "FM"])
        self.mode.select_data(special.get("mode") or "USB")
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addLayout(field("SPECIAL EVENT OR YOUR OWN FREQUENCY", self.mhz), 2)
        row.addLayout(field("MODE", self.mode), 1)
        tune = button("TUNE", "primary", on_click=self._special)
        tune.setFixedWidth(90)
        row.addWidget(tune, 0, Qt.AlignBottom)
        note = label("80 m to 10 m are the SSTV frequencies of the ARRL band plan; 6 m and 2 m are the ones usually "
                     "used. The space station sends pictures on 145.800 FM during its events (mode PD120). AUTO TUNE "
                     "on the SSTV screen goes to the one for the band the radio is on.", "note")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("SSTV FREQUENCY", "title"))
        lay.addLayout(g)
        lay.addLayout(row)
        lay.addWidget(note)
        lay.addWidget(button("CLOSE", on_click=self.reject))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(560, win.width() - 60) if win else 560)

    def _go(self, name: str, hz: int, mode: str) -> None:
        if self.panel.tune_to(name, hz, mode):
            self.accept()

    def _special(self) -> None:
        try:
            hz = int(round(float(self.mhz.text().replace(",", ".")) * 1e6))
            if not 100_000 <= hz <= 3_000_000_000:
                raise ValueError
        except ValueError:
            self.ctx.error("A frequency in MHz, such as 14.233.")
            return
        mode = self.mode.currentData()
        self.ctx.set("sstv_special", {"hz": hz, "mode": mode})
        self._go("YOUR OWN", hz, mode)


class SstvPanel(QWidget):
    wants_waterfall = False
    bandwidth = 1100.0
    _event = Signal(object)                    # decoder events, from the audio thread

    def __init__(self, page):
        super().__init__()
        self.page, self.ctx = page, page.ctx
        self.decoder = sstv.Decoder()
        self._lock = threading.Lock()
        self.source: QImage | None = None      # picture chosen by the operator
        self.source_name = ""
        self.tx_array: np.ndarray | None = None
        self.folder = Path.home() / "Documents" / "Hertzmes" / "sstv"
        self.last_saved: Path | None = None

        self.rx_view = ImageView(self.ctx.colors, "Received pictures appear here,\nline by line.")
        self.rx_info = label("LISTENING", "status")
        self.rx_mode = TouchCombo()
        for m in sstv.by_speed():
            self.rx_mode.addItem(m.name, m.name)
        self.rx_mode.setFixedWidth(150)
        rx_row = QHBoxLayout()
        rx_row.setSpacing(6)
        rx_row.addWidget(self.rx_info, 1)
        rx_row.addWidget(self.rx_mode)
        rx_row.addWidget(button("START RX NOW", on_click=self.start_rx))
        # the radio put where SSTV is: one tap for the usual frequency of the band it is on, and a
        # window with every band's, the space station's, and a frequency of the operator's own
        self.auto_btn = button("AUTO TUNE", "primary", on_click=self.auto_tune)
        self.freq_btn = button("FREQUENCIES", on_click=lambda: SstvTune(self.window(), self).exec())
        self.tuned = label("", "status")
        tune_row = QHBoxLayout()
        tune_row.setSpacing(6)
        tune_row.addWidget(self.auto_btn)
        tune_row.addWidget(self.freq_btn)
        tune_row.addWidget(self.tuned, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(tune_row)
        left.addWidget(self.rx_view, 1)
        left.addLayout(rx_row)

        self.tx_view = ImageView(self.ctx.colors)
        self.mode = TouchCombo()
        for m in sstv.by_speed():
            self.mode.addItem(f"{m.name}   {m.seconds:.0f} s", m.name)
        self.mode.select_data(self.ctx.settings.get("sstv_mode") or "Robot 36")
        self.mode.activated.connect(lambda _: self._mode_changed())
        self.overlay = button("CALLSIGN ON PICTURE", checkable=True)
        self.overlay.setChecked(bool(self.ctx.settings.get("sstv_overlay")))
        self.overlay.toggled.connect(self._overlay_toggled)
        self.crop = button("FILL FRAME", checkable=True)
        self.crop.setChecked(True)
        self.crop.toggled.connect(lambda on: (self.crop.setText("FILL FRAME" if on else "WHOLE PICTURE"),
                                              self._rebuild()))
        self.send_btn = button("SEND PICTURE", "primary", on_click=self.send)
        r1 = QHBoxLayout()
        r1.setSpacing(6)
        r1.addWidget(button("LOAD PICTURE", on_click=self.load))
        r1.addWidget(self.crop)
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        r2.addWidget(self.send_btn)
        r2.addWidget(button("STOP TX", "danger", on_click=page.stop_tx))
        self.tx_info = label("", "note")
        self.tx_info.setWordWrap(True)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.tx_view, 1)
        right.addLayout(r1)
        right.addWidget(self.overlay)
        right.addWidget(self.mode)
        right.addLayout(r2)
        right.addWidget(self.tx_info)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(290)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)
        self._event.connect(self._on_event)
        self.ctx.settingsChanged.connect(self._setting)
        self._rebuild()

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.rx_view.colors = self.tx_view.colors = self.ctx.colors
            self.rx_view.update()
            self.tx_view.update()
        elif key == "callsign":
            self._rebuild()

    # ---- tuning the radio ---------------------------------------------------------------
    def auto_tune(self) -> bool:
        """The usual SSTV frequency for the band the radio is on (or the nearest band that has one)."""
        rig = self.ctx.rig
        if not rig.connected:
            self.ctx.error("Connect a radio first (RIG page).")
            return False
        model = rig.preset.model
        fm_only = model.protocol in ("manual", "tmv71")
        return self.tune_to(*sstv.auto_frequency(rig.state.freq, model.coverage, fm_only))

    def tune_to(self, name: str, hz: int, mode: str) -> bool:
        """Put the radio on an SSTV frequency. On a radio with a separate data mode the sideband's
        data mode is chosen, so that it is the sound card the radio transmits."""
        rig = self.ctx.rig
        if not rig.connected:
            self.ctx.error("Connect a radio first (RIG page).")
            return False
        model = rig.preset.model
        if mode == "FM":
            want = Mode.FM
        elif model.data_modes:
            want = Mode.DATA_U if mode == "USB" else Mode.DATA_L
        else:
            want = Mode.USB if mode == "USB" else Mode.LSB
        rig.set_freq(hz)
        rig.set_mode(want)
        text = f"{name}: {hz / 1e6:.3f} MHz {want.value}"
        self.tuned.setText(text)
        if not rig.cat:
            self.ctx.info(f"SSTV, {text}. This radio is tuned by hand: set it there yourself.")
        else:
            self.ctx.info(f"SSTV, {text}.")
        return True

    # ---- panel interface used by the DIGI page -------------------------------------
    def activate(self, mode: str) -> None:
        self._rebuild()

    def deactivate(self) -> None:
        with self._lock:                         # audio stops when the page is left
            self.decoder.reset()
        self.rx_info.setText("LISTENING")

    def resume(self) -> None:
        pass

    def set_freq(self, hz: float) -> None:
        pass

    def status(self, peak_db: float) -> str:
        return f"IN {peak_db:+4.0f} dB"

    def tx_changed(self, active: bool) -> None:
        self.send_btn.setEnabled(not active)
        if active:
            with self._lock:                     # whatever was being received is over now
                self.decoder.reset()
            self.rx_info.setText("LISTENING")
            self.tx_info.setText(f"Sending {self.current_mode().name}: "
                                 f"{self.current_mode().seconds:.0f} s. STOP TX cancels.")
        else:
            self._describe()

    def sink(self, block) -> None:               # audio thread
        with self._lock:
            events = self.decoder.feed(block)
        if events:
            self._event.emit(events)

    # ---- transmit ------------------------------------------------------------------------
    def current_mode(self) -> sstv.Mode:
        return sstv.MODES[self.mode.currentData()]

    def _mode_changed(self) -> None:
        self.ctx.settings.set("sstv_mode", self.mode.currentData())
        self._rebuild()

    def _overlay_toggled(self, on: bool) -> None:
        self.ctx.settings.set("sstv_overlay", on)
        self._rebuild()

    def _rebuild(self) -> None:
        """Make the exact picture that will be sent, and show it."""
        mode = self.current_mode()
        call = (self.ctx.settings.get("callsign") or "").upper()
        text = call if self.overlay.isChecked() else ""
        self.tx_array = prepare(self.source if self.source is not None else test_card(mode), mode,
                                text, self.crop.isChecked())
        self.tx_view.set_image(to_qimage(self.tx_array))
        self._describe()

    def _describe(self) -> None:
        mode = self.current_mode()
        what = self.source_name or "test card (no picture loaded)"
        size = f"{self.source.width()}x{self.source.height()} -> " if self.source is not None else ""
        self.tx_info.setText(f"{what}: {size}{mode.width}x{mode.height}, {mode.seconds:.0f} s on air. "
                             "Robot 36 is the fastest; Martin M1 and Scottie S1 give the "
                             "sharpest, cleanest picture.")

    def set_source(self, img: QImage, name: str) -> bool:
        if img.isNull():
            self.ctx.error(f"Could not read {name} as a picture.")
            return False
        self.source, self.source_name = img, name
        self._rebuild()
        return True

    def load(self) -> None:
        start = str(Path.home() / "Pictures")
        path, _ = QFileDialog.getOpenFileName(self.window(), "Choose a picture to send", start, PICTURES)
        if path:
            self.set_source(QImage(path), Path(path).name)

    def send(self) -> None:
        if self.overlay.isChecked() and not self.ctx.settings.get("callsign"):
            self.ctx.error("Set your callsign in SETUP > STATION (or switch the overlay off).")
            return
        self._rebuild()
        mode = self.current_mode()
        if self.page.transmit(sstv.encode(self.tx_array, mode, self.page.amplitude()), kind="SSTV"):
            scene = self.ctx.audio.scene
            if hasattr(scene, "quiet"):          # simulator: the other station stands by
                scene.quiet(mode.seconds + 4)

    # ---- receive ---------------------------------------------------------------------------
    def start_rx(self) -> None:
        """Start receiving in the chosen mode without waiting for the header: for a
        transmission that was already under way."""
        with self._lock:
            self.decoder.start(self.rx_mode.currentData())
        self.rx_info.setText(f"{self.rx_mode.currentData()}: looking for line sync...")

    def _snapshot(self) -> QImage | None:
        with self._lock:
            img = self.decoder.image
            return to_qimage(img) if img is not None else None

    def _on_event(self, events) -> None:
        last_line = None
        for ev in events:
            if ev[0] == "start":
                self.rx_info.setText(f"RECEIVING {ev[1].upper()}")
                self._detected(ev[1])
            elif ev[0] == "joined":
                self.ctx.info(f"SSTV: {ev[1]} recognised from its line timing (the start was missed): "
                              "receiving from here on.")
            elif ev[0] == "line":
                last_line = ev[1]
            elif ev[0] == "done":
                self._finished(ev[1])
        if last_line is not None and last_line % 4 == 3:
            mode = self.decoder.mode
            self.rx_view.set_image(self._snapshot())
            if mode is not None and self.decoder.active:
                self.rx_info.setText(f"RECEIVING {mode.name.upper()}  line {last_line + 1}/{mode.height}")

    def _detected(self, name: str) -> None:
        """The mode of the picture now arriving was read from the signal: both mode boxes follow it, so
        that START and an answer are in the mode the other station is using."""
        self.rx_mode.select_data(name)
        if self.mode.currentData() != name and not self.ctx.audio.tx_active:
            self.mode.select_data(name)
            self._mode_changed()

    def _finished(self, mode_name: str) -> None:
        img = self._snapshot()
        if img is None:
            return
        self.rx_view.set_image(img)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(timesync.now()))
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{stamp}-{mode_name.replace(' ', '')}.png"
            img.save(str(path))
            self.last_saved = path
            self.rx_info.setText(f"SAVED {path.name}")
            self.ctx.info(f"SSTV picture saved to {path}")
        except OSError as e:
            self.rx_info.setText("RECEIVED (not saved)")
            self.ctx.error(f"Could not save the picture: {e}")
