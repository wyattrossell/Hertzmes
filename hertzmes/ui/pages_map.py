"""MAP page: everything heard that says where it is, on a street map in colour that needs no
internet (towns, counties, highways, rivers and lakes come with the program). APRS stations
and objects (heard by the FM radio connected, by the SDR, or from the APRS internet feed if
that is switched on), ships (AIS) and aircraft (ADS-B), each with the last few places it was
seen, and this station.

This station takes part in APRS from here too, through the mobile or handheld on the RIG page:
SEND POSITION, a BEACON that paces itself (by speed and turns with a GPS receiver, by the
clock without), messages to and from the stations on the map, and objects put on the map for
an event. Every transmission goes through the DIGI page's transmit routine, so the radio's
PTT, the TX watchdog and the band guard all apply."""

from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import adsb, aprs_sms, aprs_symbols, ax25, g3ruh, sat, secure, smartbeacon, timesync, tracks
from ..carrier import Carrier
from ..rig import Mode
from .aprs_ui import AprsDialog, AprsMessages, draw_symbol
from .widgets import restyle
from .pages_scan import geo_bearing
from .streetmap import StreetMap
from .widgets import FormDialog, button, grid_of, label, touch_scroll

OBJECT_AGAIN_S = 600.0       # an object is sent again this often while BEACON is on, so it stays on others' maps

# their colours in a map palette
KIND_KEYS = {tracks.APRS: "aprs", tracks.SHIP: "ship", tracks.PLANE: "plane", tracks.BALLOON: "balloon"}


class TrackMap(StreetMap):
    """The street map, with what has been heard drawn over it."""

    on_tap = None                # fn(lat, lon) -> True if the tap was for it (a place being set), else the tap picks

    def mouseReleaseEvent(self, e):
        tapped = self._press is not None and not self._dragged
        if tapped and self.on_tap is not None and self.on_tap(*self.latlon(e.position().x(), e.position().y())):
            self._press = None
            return
        super().mouseReleaseEvent(e)

    def _overlay(self, p: QPainter) -> None:
        super()._overlay(p)                      # the scale, and this station
        c = self.pal
        area = QRectF(self.rect()).adjusted(-20, -20, 20, 20)
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        labels = len(self.tracks) <= 60 or self.zoom >= 7
        for t in self.tracks:
            colour = QColor(c[KIND_KEYS[t.kind]])
            if len(t.trail) > 1:                 # where it has been
                faint = QColor(colour)
                faint.setAlpha(170)
                p.setPen(QPen(faint, 2.0))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF([self.xy(la, lo) for la, lo in t.trail]))
            mid = self.xy(t.lat, t.lon)
            if t.aim is not None:                # a balloon: where it will come down
                land = self.xy(t.aim[0], t.aim[1])
                p.setPen(QPen(colour, 1.6, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawLine(mid, land)
                p.setPen(QPen(QColor(c["halo"]), 5))
                for dx, dy in ((7, 7), (7, -7)):
                    p.drawLine(QPointF(land.x() - dx, land.y() - dy), QPointF(land.x() + dx, land.y() + dy))
                p.setPen(QPen(colour, 2.6))
                for dx, dy in ((7, 7), (7, -7)):
                    p.drawLine(QPointF(land.x() - dx, land.y() - dy), QPointF(land.x() + dx, land.y() + dy))
                self._text(p, land.x() + 10, land.y() + 4, "LANDS HERE?" if t.aim[2] else "LANDS HERE", font,
                           c[KIND_KEYS[t.kind]], c["halo"])
            if not area.contains(mid):
                continue
            ring = QPen(QColor(c["home"]), 3) if t.key == self.chosen else QPen(QColor(c["halo"]), 1.6)
            p.setPen(ring)
            p.setBrush(colour)
            if t.course is not None and t.kind != tracks.APRS:          # a pointer, nose along the course
                a = math.radians(t.course)
                r = 9.0
                tip = QPointF(mid.x() + r * math.sin(a), mid.y() - r * math.cos(a))
                left = QPointF(mid.x() + 0.6 * r * math.sin(a + 2.5), mid.y() - 0.6 * r * math.cos(a + 2.5))
                right = QPointF(mid.x() + 0.6 * r * math.sin(a - 2.5), mid.y() - 0.6 * r * math.cos(a - 2.5))
                p.drawPolygon(QPolygonF([tip, left, mid, right]))
            elif t.kind == tracks.SHIP:
                p.drawRect(QRectF(mid.x() - 5, mid.y() - 5, 10, 10))
            elif t.kind == tracks.APRS:          # what its symbol says it is: a car, a house, a digipeater...
                draw_symbol(p, mid, aprs_symbols.shape(t.symbol), colour, ring)
            else:
                p.drawEllipse(mid, 5.5, 5.5)
            if labels or t.key == self.chosen:
                self._text(p, mid.x() + 9, mid.y() + 4, t.label, font, c[KIND_KEYS[t.kind]], c["halo"])


ISS_PACKET_HZ = 145_825_000          # the space station's packet digipeater, up and down (from memory, long-standing)


class MapPage(QWidget):
    heard = Signal(object, bool)             # an ax25.Frame from the sound engine's thread; True = 9600 baud
    packetLine = Signal(str)                 # a line for the PACKETS HEARD window

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.map = TrackMap(ctx.colors, ctx.settings.get("theme"), ctx.settings.get("map_style") or "day")
        self.map.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.map.on_pick = self._picked
        # the streets inside towns are fetched a county at a time, from a window of their own: its
        # button sits on the map's corner (the row under the map has no room for one more)
        self.streets_btn = button("STREETS", on_click=self._streets)
        corner = QVBoxLayout(self.map)
        corner.setContentsMargins(8, 8, 8, 8)
        corner.addWidget(self.streets_btn, 0, Qt.AlignTop | Qt.AlignRight)
        zoom = QHBoxLayout()
        zoom.setSpacing(6)
        for text, step in (("-", -1), ("+", 1)):
            b = button(text, on_click=lambda _=False, s=step: self.map.step_zoom(s))
            b.setFixedWidth(48)
            zoom.addWidget(b)
        zoom.addWidget(button("HOME", on_click=self._home))
        zoom.addWidget(button("ALL", on_click=self._fit))
        self.dark_btn = button("DARK", checkable=True)      # the map in dark colours instead of daylight ones
        self.dark_btn.setChecked(ctx.settings.get("map_style") == "dark")
        self.dark_btn.toggled.connect(self._dark)
        zoom.addWidget(self.dark_btn)
        self.counts = label("", "status")
        self.counts.setWordWrap(True)
        self.counts.setMinimumWidth(40)
        zoom.addWidget(self.counts, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addLayout(zoom)

        s = ctx.settings
        shown = set(s.get("map_kinds") or [tracks.APRS, tracks.SHIP, tracks.PLANE, tracks.BALLOON])
        self.kind_btns = {}
        for kind, text in ((tracks.APRS, "APRS"), (tracks.SHIP, "SHIPS"), (tracks.PLANE, "PLANES"),
                           (tracks.BALLOON, "SONDES")):
            b = button(text, checkable=True)
            b.setChecked(kind in shown)
            b.toggled.connect(self._kinds)
            self.kind_btns[kind] = b
        self.air_btn = button("LISTEN 1090", checkable=True)       # a HackRF on 1090 MHz while this page is open
        self.air_btn.setChecked(bool(s.get("map_air")))
        self.air_btn.toggled.connect(self._air_toggled)
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row)
        self.info = label("", "status")
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignTop)
        self.info.setMinimumHeight(80)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addLayout(grid_of(self.kind_btns.values(), 2, spacing=4))
        right.addWidget(self.list, 1)
        # the rotator turned to whatever is chosen on the map, and kept on it as it moves
        self.point_btn = button("POINT ANTENNA", checkable=True)
        self.point_btn.toggled.connect(self._point_toggled)
        self._pointed = (None, None)
        both = QHBoxLayout()
        both.setSpacing(4)
        both.addWidget(self.point_btn)
        both.addWidget(self.air_btn)
        # this station's own APRS, through the radio connected on the RIG page
        self.send_btn = button("SEND POSITION", "primary", on_click=lambda: self.send_position())
        self.beacon_btn = button("BEACON", checkable=True)      # off at every start: a transmission is switched on
        self.beacon_btn.toggled.connect(self._beacon_toggled)
        self.msg_btn = button("MESSAGES", on_click=self._messages)
        self.aprs_btn = button("MY APRS", on_click=self._my_aprs)
        mine = QHBoxLayout()
        mine.setSpacing(4)
        mine.addWidget(self.send_btn, 3)
        mine.addWidget(self.beacon_btn, 2)
        more = QHBoxLayout()
        more.setSpacing(4)
        more.addWidget(self.msg_btn)
        more.addWidget(self.aprs_btn)
        right.addWidget(self.info)
        right.addLayout(mine)
        right.addLayout(more)
        right.addLayout(both)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(270)
        self.sb = smartbeacon.SmartBeacon()
        self._out: list = []                     # messages waiting for their acknowledgement (see _again)
        self.carrier = Carrier()                 # is somebody sending a packet right now?
        ctx.audio.monitors.append(self._listen)
        # every packet the radio hears, whatever it is: listed (MY APRS > PACKETS HEARD), and repeated
        # when the digipeater is on. Positions and messages reach the map through the decoders.
        self.dem, self.dem9 = ax25.Demodulator(), g3ruh.Demodulator()
        self._dem_lock = threading.Lock()
        self.packets: list[str] = []
        self.packet_count = 0
        self.dupes = ax25.Dupes()                # what has been repeated lately (digipeater)
        self.repeated = 0
        self.heard.connect(self._packet)
        ctx.decodedText.connect(self._decoded_text)
        self._last_course: float | None = None
        self._arm = ""                           # "spot" or "object": what the next tap on the map is for
        self._objects: dict = {}                 # the objects this station put on the map: name -> [lat, lon, symbol, comment, sent]
        self._sound_on = False
        self._unread = 0
        self.map.on_tap = self._tapped
        self.beat = QTimer(self)                 # once a second: is a beacon due?
        self.beat.timeout.connect(self._beat)
        ctx.aprsInbox.connect(self._inbox)
        ctx.aprsAckWanted.connect(self._ack)
        ctx.rig.connectionChanged.connect(lambda *_: QTimer.singleShot(0, self._sync_sound))

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        self._rows: list[str] = []
        self._fitted = False
        ctx.tracksChanged.connect(self._changed)
        ctx.settingsChanged.connect(self._setting)
        self.timer = QTimer(self)                # ages, and what has been forgotten
        self.timer.timeout.connect(self.refresh)
        self._pending = False

    # ---- showing --------------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.map.home = self._home_place()
        self.map.home_label = (self.ctx.settings.get("callsign") or "").upper()
        self.timer.start(5000)
        self.beat.start(1000)
        self.show_digi()
        self._unread = 0
        self._show_msg_btn()
        QTimer.singleShot(0, self._sync_sound)   # after the page being left has let go of the sound
        if self.air_btn.isChecked():
            self._air_toggled(True)
        self.refresh()
        if not self._fitted:
            self._fitted = True
            self._fit()

    def hideEvent(self, e):
        self.timer.stop()
        self.beat.stop()
        if self.beacon_btn.isChecked():          # the beacon belongs to this page: it stops with it, and says so
            self.beacon_btn.setChecked(False)
            self.ctx.info("The APRS beacon is off: it runs only while the MAP page is showing.")
        QTimer.singleShot(0, self._sync_sound)
        if self.air_btn.isChecked():
            self.ctx.air.stop()                  # the HackRF is free for the other pages again
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
        elif key in ("grid", "aprs_spot"):
            self.map.home = self._home_place()
            self.map.update()

    def _dark(self, on: bool) -> None:
        self.ctx.settings.set("map_style", "dark" if on else "day")
        self.map.set_style("dark" if on else "day")

    def _home_place(self):
        place = self.my_place()
        return (place[0], place[1]) if place else None

    # ---- this station's own APRS ---------------------------------------------------------------------
    def my_place(self):
        """(lat, lon, where that came from) of this station: the GPS receiver, else a spot tapped
        on the map, else the middle of the grid square. None if none of them is known."""
        fix = getattr(self.ctx.time, "gps_fix", None)
        if fix is not None:
            return fix[0], fix[1], "the GPS receiver"
        spot = self.ctx.settings.get("aprs_spot")
        if isinstance(spot, (list, tuple)) and len(spot) == 2:
            return float(spot[0]), float(spot[1]), "the spot you tapped on the map"
        obs = self.ctx.observer()
        if obs is not None:
            return obs.lat, obs.lon, "the middle of your grid square (kilometres wide: tap MY SPOT for better)"
        return None

    def _sync_sound(self) -> None:
        """While this page shows, the connected radio's sound runs: that is what hears other
        stations' packets, and what a packet of ours is played into."""
        ctx, rig = self.ctx, self.ctx.rig
        p = rig.preset if rig.connected else None
        want = self.isVisible() and p is not None and not rig.receive_only and \
            (p.model.protocol == "sim" or bool(p.rx_in))     # never "whatever Windows' microphone is"
        if want and (not self._sound_on or not ctx.audio.running):
            ctx.hold_audio("map")
            ctx.audio.scene = None
            ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
        elif not want and self._sound_on:
            ctx.release_audio("map")
        self._sound_on = bool(want)
        # 9600 baud needs the sound card's sound as it comes (48 kHz), from a radio's flat DATA socket
        if want and self.baud == 9600:
            ctx.audio.fast_sink = self._fast_sink
        elif ctx.audio.fast_sink == self._fast_sink:
            ctx.audio.fast_sink = None

    def can_send(self) -> str:
        """"" when a packet can go out now, otherwise why not, in words for the operator."""
        ctx, rig = self.ctx, self.ctx.rig
        if not rig.connected:
            return "Connect the mobile or handheld on the RIG page first: APRS goes out through it."
        if rig.receive_only:
            return "This is a receiver: it shows other stations, but nothing can be sent with it."
        if not ctx.aprs_call():
            return "Set your callsign in SETUP > STATION first."
        st = rig.state
        mode = st.mode.value if st.mode else ""
        want = int(ctx.settings.get("aprs_freq") or 144_390_000)
        if rig.cat and mode not in ("FM", "DATA-FM"):
            return f"APRS is sent in FM, and the radio is in {mode or 'another mode'}: MY APRS > TUNE THE RADIO."
        by_iss = (ctx.settings.get("aprs_path") or "") == "ARISS" and abs(int(st.freq) - ISS_PACKET_HZ) <= 1500
        if rig.cat and abs(int(st.freq) - want) > 1500 and not by_iss:
            return (f"The radio is on {st.freq / 1e6:.4f} MHz, not on the APRS frequency {want / 1e6:.3f}: "
                    "MY APRS > TUNE THE RADIO puts it there.")
        if not ctx.audio.running:
            return "The radio's sound is not running: check its two sound devices in SETUP > RADIOS."
        return ""

    def tune_aprs(self) -> None:
        rig = self.ctx.rig
        hz = int(self.ctx.settings.get("aprs_freq") or 144_390_000)
        if not rig.connected:
            self.ctx.error("Connect the radio on the RIG page first.")
        elif not rig.cat:
            rig.set_freq(hz)
            rig.set_mode(Mode.FM)
            self.ctx.info(f"Set the radio to {hz / 1e6:.3f} MHz FM yourself: the computer cannot tune this one.")
        else:
            rig.set_freq(hz)
            rig.set_mode(Mode.FM)
            self.ctx.info(f"The radio is going to {hz / 1e6:.3f} MHz FM, the APRS frequency.")

    def _transmit(self, info: bytes, quiet: bool = False) -> bool:
        why = self.can_send()
        if why:
            if not quiet:
                self.ctx.error(why)
            return False
        path = [x for x in (self.ctx.settings.get("aprs_path") or "").split(",") if x]
        digi = self.window().digi_page
        try:
            frame = ax25.aprs_frame(self.ctx.aprs_call(), info, path)
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a packet: {e}")
            return False
        if not self._send_frame(frame):
            return False
        if info[:1] == b":":                     # a message or an acknowledgement: kept for looking at later
            self.ctx.aprs_note(f"OUT radio    {frame}")
        return True

    def _send_frame(self, frame) -> bool:
        """One frame to the radio, at the speed chosen (1200, or 9600 through the radio's 9600 port)."""
        digi, fast = self.window().digi_page, self.baud == 9600
        try:
            sound = (g3ruh.modulate if fast else ax25.modulate)(frame, amplitude=digi.amplitude())
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a packet: {e}")
            return False
        return bool(digi.transmit(sound, fast=fast, kind="PKT"))

    def send_position(self, quiet: bool = False) -> bool:
        """Send where this station is, once."""
        place = self.my_place()
        if place is None:
            if not quiet:
                self.ctx.error("Where you are is not known: set your grid in SETUP > STATION, or MY APRS > MY SPOT.")
            return False
        lat, lon, source = place
        s = self.ctx.settings
        try:
            info = ax25.position_info(lat, lon, s.get("aprs_symbol") or "/-", (s.get("aprs_comment") or "")[:43])
        except ValueError as e:
            self.ctx.error(f"The position cannot be sent: {e}")
            return False
        if not self._transmit(info, quiet):
            return False
        self.map.home = (lat, lon)
        self.map.update()
        if not quiet:
            self.ctx.info(f"Position sent as {self.ctx.aprs_call()}: {abs(lat):.4f}{'N' if lat >= 0 else 'S'} "
                          f"{abs(lon):.4f}{'E' if lon >= 0 else 'W'}, from {source}.")
        return True

    def _beacon_toggled(self, on: bool) -> None:
        if not on:
            return
        why = self.can_send() or ("" if self.my_place() else "Where you are is not known: MY APRS > MY SPOT.")
        if why:
            self.ctx.error(why)
            self.beacon_btn.setChecked(False)
            return
        s = self.ctx.settings
        self.sb = smartbeacon.SmartBeacon(plain_s=60.0 * int(s.get("aprs_beacon_min") or 10))
        gps = getattr(self.ctx.time, "gps_fix", None) is not None
        self.ctx.info("BEACON is on: your position goes out now, then " +
                      ("as you move (often when fast or turning, every half hour when parked)." if gps else
                       f"every {int(s.get('aprs_beacon_min') or 10)} minutes (no GPS to pace it).")
                      + " It stops when you leave this page.")
        self._beat()

    def _listen(self, block) -> None:            # the sound engine's thread
        if not self._sound_on:                   # only while this page has the radio's sound
            return
        self.carrier.feed(block)
        if self.baud == 9600:
            return                               # that speed is decoded from the 48 kHz sound instead
        with self._dem_lock:
            frames = self.dem.feed(block)
        for f in frames:
            self.heard.emit(f, False)

    def _fast_sink(self, block) -> None:         # the sound engine's thread, 48 kHz
        with self._dem_lock:
            frames = self.dem9.feed(block)
        for f in frames:
            self.heard.emit(f, True)

    # ---- every packet heard: the list, the space station, the digipeater -------------------------------
    @property
    def baud(self) -> int:
        return 9600 if int(self.ctx.settings.get("pkt_baud") or 1200) == 9600 else 1200

    def set_baud(self, baud: int) -> None:
        self.ctx.settings.set("pkt_baud", int(baud))
        with self._dem_lock:
            self.dem, self.dem9 = ax25.Demodulator(), g3ruh.Demodulator()
        self._sync_sound()
        if int(baud) == 9600:
            self.ctx.info("9600-baud packet: the radio's DATA socket has to be set to 9600 (a menu on the radio), "
                          "and the sound interface wired to it. Ordinary APRS is 1200.")

    def note(self, line: str) -> None:
        self.packets.append(line)
        del self.packets[:-400]
        self.packetLine.emit(line)

    def _mycall(self) -> str:
        return (self.ctx.settings.get("callsign") or "").upper().strip()

    def _packet(self, frame, fast: bool) -> None:
        self.packet_count += 1
        rep = ax25.parse_aprs(frame)
        if fast:                                 # the decoders only hear 1200 baud from a radio's sound
            if rep.lat is not None:
                self.ctx.positionHeard.emit("aprs", rep)
            elif rep.kind in ("message", "ack", "rej"):
                self.ctx.aprs_heard(rep)
        stamp = time.strftime("%H:%M", time.gmtime(timesync.now()))
        via = f" via {','.join(frame.path)}" if frame.path else ""
        mine = self.ctx.same_aprs(frame.source) == self.ctx.same_aprs(self.ctx.aprs_call()) and bool(self._mycall())
        text = rep.summary() if rep.kind != "other" else str(frame)
        self.note(f"{stamp} {'(my own) ' if mine else ''}{text}{via}" + ("  (9600)" if fast else ""))
        if ax25.via_space_station(frame):
            self.note("      >> REPEATED BY THE SPACE STATION")
            if mine:
                self.ctx.info("Your packet went up to the space station and came back down: it was repeated.")
        self._digipeat(frame)

    def _decoded_text(self, kind: str, freq: int, text: str) -> None:
        """With an SDR as the receiver there is no sound of the radio's to decode here: the list
        takes what the decoders say they heard."""
        if kind in ("APRS", "PACKET") and self.ctx.sdr_rx():
            self.packet_count += 1
            self.note(f"{time.strftime('%H:%M', time.gmtime(timesync.now()))} {text}")

    def _digipeat(self, frame) -> None:
        """With the digipeater on, and this page showing: send again a packet that asks for it, once."""
        mode = self.ctx.settings.get("aprs_digi") or ""
        me = self._mycall()
        if not mode or not me or not self.isVisible():
            return
        again = ax25.digipeat(frame, me, mode)
        if again is None or not self.dupes.fresh(frame, time.monotonic()) or self.can_send():
            return
        if self._send_frame(again):
            self.repeated += 1
            self.note(f"      [DIGI] repeated for {frame.source} as {','.join(again.path)}")

    def show_digi(self) -> None:
        """MY APRS reads DIGI ON, in red, while this station repeats what it hears."""
        on = bool(self.ctx.settings.get("aprs_digi"))
        self.aprs_btn.setText("DIGI ON" if on else "MY APRS")
        self.aprs_btn.setProperty("kind", "danger" if on else "")
        restyle(self.aprs_btn)

    def iss_setup(self) -> None:
        """Everything for a pass of the space station's digipeater: its frequency, FM, and ARISS
        as the path, so that SEND POSITION and messages go by way of it."""
        self.ctx.settings.set("aprs_path", "ARISS")
        rig = self.ctx.rig
        if rig.connected:
            rig.set_freq(ISS_PACKET_HZ)
            rig.set_mode(Mode.FM)
        self.ctx.info("Set for the space station: 145.825 MHz FM both ways, packets addressed by way of ARISS. "
                      + ("" if rig.connected and rig.cat else "Put the radio there yourself. ")
                      + "One position or message a pass is plenty; it is shared by everyone under it. "
                      "Afterwards choose your usual PATH again and TUNE THE RADIO in MY APRS.")

    def iss_pass_text(self) -> str:
        obs = self.ctx.observer()
        name = next((n for n in sat.load_cached_tle() if "ISS" in n.upper().split() or n.upper().startswith("ISS")),
                    None)
        if obs is None:
            return "Set your grid locator in SETUP > STATION to see when the space station next passes."
        if name is None:
            return "No orbital elements stored: SAT > UPDATE ELEMENTS while online, to see the next pass here."
        try:
            p = next(iter(sat.next_passes(sat.load_cached_tle()[name], obs, hours=36, min_el=8, limit=1)), None)
        except ValueError as e:
            return str(e)
        if p is None:
            return "The space station does not pass above 8° here in the next day and a half."
        now = sat.utcnow()
        if p.aos <= now <= p.los:
            return f"The space station is UP NOW until {p.los:%H:%M} UTC (highest {p.max_el:.0f}°)."
        mins = (p.aos - now).total_seconds() / 60
        return (f"Next pass of the space station: {p.aos:%H:%M} to {p.los:%H:%M} UTC, up to {p.max_el:.0f}°, in "
                f"{mins:.0f} minutes. The SAT page tracks it with the rotator.")

    # A message with a number is sent again until its acknowledgement comes: after 30 s, then 1, 2 and
    # 4 minutes (five transmissions in seven and a half minutes), each one waiting for a moment when
    # nothing is going out and nobody is heard sending a packet. Only while this page is showing.
    AGAIN_S = (30.0, 60.0, 120.0, 240.0)
    WAIT_S = 20.0           # how long the last one is given before the message is called unanswered

    def _queue(self, to: str, info: bytes, msgid: str, sent: bool) -> None:
        self._out.append({"to": to, "info": info, "msgid": msgid, "tries": 1 if sent else 0,
                          "next": time.monotonic() + (self.AGAIN_S[0] if sent else 0.0)})

    def _record(self, job):
        for m in reversed(self.ctx.aprs_mail):
            if m["dir"] == "out" and m["msgid"] == job["msgid"] and m["call"] == job["to"]:
                return m
        return None

    def _again(self) -> None:
        """Once a second: the next message that is due goes out again, if the channel is free."""
        now = time.monotonic()
        for job in list(self._out):
            m = self._record(job)
            if m is None or m["acked"]:
                self._out.remove(job)
            elif job["tries"] > len(self.AGAIN_S) and now >= job["next"]:
                self._out.remove(job)
                m["gave_up"] = True
                self.ctx.error(f"No answer from {job['to']} to message {job['msgid']} after {job['tries']} tries. "
                               "It is still in MESSAGES; send it again when the path is better.")
                self.ctx.aprsInbox.emit()
        due = next((j for j in self._out if now >= j["next"]), None)
        rig, digi = self.ctx.rig, self.window().digi_page
        if due is None or self.ctx.audio.tx_active or digi.tx_pending or (rig.connected and rig.state.ptt) \
                or self.carrier.busy() or self.can_send():
            return
        if self._transmit(due["info"], quiet=True):
            due["tries"] += 1
            gaps = self.AGAIN_S
            due["next"] = now + (gaps[due["tries"] - 1] if due["tries"] <= len(gaps) else self.WAIT_S)
            m = self._record(due)
            if m is not None:
                m["tries"] = due["tries"]
                self.ctx.aprsInbox.emit()

    def _beat(self) -> None:
        """Once a second while the page shows: a message again if one is due, the position if the
        beacon says it is time, and the objects again when they are due."""
        if not self.isVisible():
            return
        self._again()
        if not self.beacon_btn.isChecked():
            return
        rig, digi = self.ctx.rig, self.window().digi_page
        if self.ctx.audio.tx_active or digi.tx_pending or (rig.connected and rig.state.ptt):
            return                               # something is going out: next second
        now = time.monotonic()
        t = self.ctx.time
        speed = course = None
        if getattr(t, "gps_fix", None) is not None and getattr(t, "gps_speed", None) is not None:
            speed = t.gps_speed
            course = t.gps_course if t.gps_course is not None else (self._last_course or 0.0)
        if self.sb.due(now, speed, course):
            if self.send_position(quiet=True):
                self.sb.sent(now, course)
                self._last_course = course
            else:
                self.beacon_btn.setChecked(False)
                self.ctx.error("BEACON switched off: " + (self.can_send() or "the position could not be sent."))
            return
        for name, obj in self._objects.items():
            if now - obj[4] >= OBJECT_AGAIN_S:
                obj[4] = now
                self._send_object(name, obj, alive=True, quiet=True)
                return

    # ---- a tap on the map that sets a place ------------------------------------------------------------
    def _tapped(self, lat: float, lon: float) -> bool:
        what, self._arm = self._arm, ""
        if what == "spot":
            self.ctx.settings.set("aprs_spot", [round(lat, 5), round(lon, 5)])
            self.map.home = self._home_place()
            self.map.update()
            self.ctx.info("That is where your position is sent from now (until a GPS receiver says otherwise).")
            return True
        if what == "object":
            v = FormDialog.ask(self.window(), "AN OBJECT FOR EVERYONE'S MAP", [
                ("name", "ITS NAME (9 LETTERS AT MOST: CHECKPT 1, AID STN, START)", "", False),
                ("text", "WORDS WITH IT (OPTIONAL)", "", False)], "SEND IT",
                "It is transmitted so that every APRS radio and map at the event shows it there.")
            if v is None or not v["name"].strip():
                return True
            name = v["name"].strip()[:9]
            obj = [lat, lon, "//", v["text"].strip()[:43], time.monotonic()]
            if self._send_object(name, obj, alive=True):
                self._objects[name] = obj
            return True
        return False

    def _send_object(self, name: str, obj: list, alive: bool, quiet: bool = False) -> bool:
        try:
            info = ax25.object_info(name, obj[0], obj[1], obj[2], obj[3], alive=alive, when=timesync.now())
        except ValueError as e:
            self.ctx.error(f"That object cannot be sent: {e}")
            return False
        if not self._transmit(info, quiet):
            return False
        frame = ax25.aprs_frame(self.ctx.aprs_call(), info, [])
        self.ctx.tracks.aprs(ax25.parse_aprs(frame), timesync.now())     # on this map at once (or off it)
        if not quiet:
            self.ctx.info(f"Object {name} sent." if alive else f"Object {name} taken off the map.")
        self.refresh()
        return True

    def _my_object(self) -> str:
        """The name of the object chosen on the map, if it is one this station put there."""
        key = self.map.chosen or ""
        name = key.split(":", 1)[1] if key.startswith(tracks.APRS + ":") else ""
        return name if name in self._objects else ""

    # ---- messages ------------------------------------------------------------------------------------------
    def send_message(self, to: str, text: str) -> bool:
        to, text = to.upper().strip(), text.strip()
        if not to or not text:
            self.ctx.error("A message needs a callsign to go to, and some text.")
            return False
        try:
            payload = self.ctx.protect_text(text)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return False
        if len(payload.encode("utf-8")) > ax25.MESSAGE_MAX:
            self.ctx.error(f"Too long for one APRS message ({len(payload)} characters; {ax25.MESSAGE_MAX} is the "
                           "most). Shorten it.")
            return False
        n = int(self.ctx.settings.get("aprs_msgid") or 0) % 999 + 1
        self.ctx.settings.set("aprs_msgid", n)
        try:
            info = ax25.message_info(to, payload, str(n))
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a message: {e}")
            return False
        why = self.can_send()
        if why:
            self.ctx.error(why)
            return False
        rig, digi = self.ctx.rig, self.window().digi_page
        wait = bool(self.ctx.audio.tx_active or digi.tx_pending or rig.state.ptt or self.carrier.busy())
        if not wait and not self._transmit(info):
            return False
        self.ctx.aprs_sent(to, text, str(n))
        self._queue(to, info, str(n), sent=not wait)
        self.ctx.info(f"Message {n} to {to} " + ("waits for the channel to be free. " if wait else "sent. ")
                      + "It is sent again until they say they have it (five times at most).")
        return True

    def send_text(self, to: str, text: str) -> bool:
        """A text to a mobile telephone, through the APRS text gateway. `to` is a number or one of
        the operator's own names for one."""
        try:
            digits = aprs_sms.Phones(self.ctx.settings).find(to)
            message = aprs_sms.compose(digits, text)
            if self.ctx.protect_text(message) != message:
                self.ctx.error("A text to a telephone has to go in clear: the gateway cannot read anything else. "
                               "Switch encryption and signing off on the SECURE page for this one.")
                return False
        except (ValueError, secure.SecureError) as e:
            self.ctx.error(str(e))
            return False
        return self.send_message(aprs_sms.GATEWAY, message)

    def ask_texts(self) -> bool:
        """Ask the gateway for the texts that came while this station was not on the air."""
        return self.send_message(aprs_sms.GATEWAY, aprs_sms.MISSED)

    def _chosen_call(self) -> str:
        key = self.map.chosen or ""
        name = key.split(":", 1)[1] if key.startswith(tracks.APRS + ":") else ""
        return "" if name in self._objects or " " in name else name

    def _messages(self) -> None:
        name = self._my_object()
        if name:                                 # the button reads REMOVE OBJECT then
            obj = self._objects.pop(name)
            if not self._send_object(name, obj, alive=False):
                self._objects[name] = obj
            self._show_msg_btn()
            return
        self._unread = 0
        self._show_msg_btn()
        AprsMessages(self.window(), self, self._chosen_call()).exec()

    def _show_msg_btn(self) -> None:
        if self._my_object():
            self.msg_btn.setText("REMOVE OBJECT")
        else:
            self.msg_btn.setText(f"MESSAGES ({self._unread})" if self._unread else "MESSAGES")

    def _inbox(self) -> None:
        """A message arrived (or one of ours was acknowledged)."""
        mail = self.ctx.aprs_mail
        if mail and mail[-1]["dir"] == "in" and not mail[-1].get("counted"):
            mail[-1]["counted"] = True
            self._unread += 1
        self._show_msg_btn()

    ACK_GAP_S = 20          # the same message by radio and by the internet feed, moments apart, gets one answer

    def _ack(self, call: str, msgid: str) -> None:
        """Say by radio that a numbered message arrived, if the operator switched that on (it is a
        transmission). Whichever way the message came: the answer goes out on the air, and an
        internet gateway that hears it passes it on. A message sent again is answered again."""
        if not self.ctx.settings.get("aprs_ack") or not self.isVisible() or self.can_send():
            return
        now = time.monotonic()
        self._acked = {k: t for k, t in getattr(self, "_acked", {}).items() if now - t < self.ACK_GAP_S}
        if (call, msgid) in self._acked:
            return
        self._acked[(call, msgid)] = now
        QTimer.singleShot(1500, lambda: self._transmit(ax25.ack_info(call, msgid), quiet=True))

    def _my_aprs(self) -> None:
        dlg = AprsDialog(self.window(), self)
        if dlg.exec() == QDialog.Accepted and dlg.arm:
            self._arm = dlg.arm
            self.ctx.info("Now tap the map where you are. Zoom in first to be exact." if dlg.arm == "spot" else
                          "Now tap the map where the object goes.")
        self.map.home = self._home_place()
        self.map.update()
        self.show_digi()
        self.refresh()

    def _changed(self) -> None:
        if self.isVisible() and not self._pending:        # many reports can arrive at once: draw once
            self._pending = True
            QTimer.singleShot(300, self.refresh)

    def _kinds(self) -> None:
        self.ctx.settings.set("map_kinds", [k for k, b in self.kind_btns.items() if b.isChecked()])
        self.refresh()

    def _air_toggled(self, on: bool) -> None:
        self.ctx.settings.set("map_air", bool(on))
        if not self.isVisible():
            return
        if on:
            if not self.ctx.start_aircraft():
                self.air_btn.setChecked(False)
        else:
            self.ctx.air.stop()
        self.refresh()

    def refresh(self) -> None:
        self._pending = False
        now = timesync.now()
        kinds = {k for k, b in self.kind_btns.items() if b.isChecked()}
        items = self.ctx.tracks.current(now, kinds)
        self.map.tracks = items
        self.map.update()
        home = self._home_place()

        def away(t):
            return adsb.distance_km(home[0], home[1], t.lat, t.lon) if home else 0.0

        ordered = sorted(items, key=away)
        keep = self.map.chosen
        self._rows = [t.key for t in ordered]
        self.list.blockSignals(True)
        self.list.clear()
        for t in ordered:
            ago = (now - t.seen) / 60
            when = "now" if ago < 1 else f"{ago:.0f}m"
            far = f"{away(t):4.0f}km" if home else ""
            self.list.addItem(f"{t.label[:10]:<10} {far} {when:>4}")
        if keep in self._rows:
            self.list.setCurrentRow(self._rows.index(keep))
        self.list.blockSignals(False)
        self._point()
        n = {k: sum(1 for t in items if t.kind == k) for k in self.kind_btns}
        air = " Listening on 1090 MHz." if self.ctx.air.running else ""
        sondes = f"  {n[tracks.BALLOON]} sondes." if n[tracks.BALLOON] else ""
        net = f" Internet feed: {self.ctx.aprs_feed_state}." if self.ctx.settings.get("aprsis") else ""
        self.counts.setText(f"{n[tracks.APRS]} APRS  {n[tracks.SHIP]} ships  {n[tracks.PLANE]} planes.{sondes}{air}{net}")
        self._show_msg_btn()
        if keep:
            self._describe(keep)
        elif not items:
            self.info.setText("Nothing with a position heard yet. APRS comes from the FM radio or the SDR on the "
                              "APRS frequency (MY APRS tunes it); ships from the SDR on 161.975 or 162.025 MHz; "
                              "aircraft from LISTEN 1090 with a HackRF; balloons from the SDR on 400 to 406 MHz.")

    # ---- choosing --------------------------------------------------------------------------------
    # ---- the rotator ----------------------------------------------------------------------------------
    def _point_toggled(self, on: bool) -> None:
        self._pointed = (None, None)
        if not on:
            return
        rotor = self.ctx.rotor
        why = ("Connect the rotator first (SETUP > ROTATOR)." if not rotor.connected else
               "Not while a satellite pass is being tracked." if rotor.pass_active else
               "Set your grid locator in SETUP > STATION first." if self._home_place() is None else
               "" if self.map.chosen else "Tap something on the map or in the list first.")
        if why:
            self.ctx.error(why)
            self.point_btn.setChecked(False)
        else:
            self._point()

    def _point(self) -> None:
        """POINT ANTENNA is on: turn to the thing chosen, and again whenever it has moved 2 degrees."""
        if not self.point_btn.isChecked():
            return
        rotor, home = self.ctx.rotor, self._home_place()
        t = next((t for t in self.map.tracks if t.key == self.map.chosen), None)
        if t is None or home is None or not rotor.connected or rotor.pass_active:
            return
        az, el = tracks.look_at(home[0], home[1], t)
        last_az, last_el = self._pointed
        if last_az is None or abs((az - last_az + 180) % 360 - 180) >= 2 or abs(el - last_el) >= 2:
            self._pointed = (az, el)
            rotor.goto(round(az) % 360, round(el))

    def _picked(self, key: str) -> None:
        self.map.chosen = key
        self._show_msg_btn()
        self._pointed = (None, None)
        self._point()
        self.map.update()
        if key in self._rows:
            self.list.blockSignals(True)
            self.list.setCurrentRow(self._rows.index(key))
            self.list.blockSignals(False)
        self._describe(key)

    def _row(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            key = self._rows[row]
            self.map.chosen = key
            self._show_msg_btn()
            t = next((t for t in self.map.tracks if t.key == key), None)
            if t is not None:
                self.map.view(t.lat, t.lon)
            self._pointed = (None, None)
            self._point()
            self.map.update()
            self._describe(key)

    def _describe(self, key: str) -> None:
        t = next((t for t in self.map.tracks if t.key == key), None)
        if t is None:
            self.info.setText("")
            return
        home = self._home_place()
        where = f"{abs(t.lat):.4f}{'N' if t.lat >= 0 else 'S'} {abs(t.lon):.4f}{'E' if t.lon >= 0 else 'W'}"
        if home:
            km = adsb.distance_km(home[0], home[1], t.lat, t.lon)
            where += f", {km:.0f} km away, bearing {geo_bearing(home[0], home[1], t.lat, t.lon):03.0f}°"
        ago = timesync.now() - t.seen
        when = "just now" if ago < 60 else f"{ago / 60:.0f} minutes ago"
        what = aprs_symbols.describe(t.symbol) if t.kind == tracks.APRS and t.symbol else ""
        self.info.setText(f"{t.detail or t.label}\n{where}. Heard {when}." + (f" Symbol: {what}." if what else ""))

    def _streets(self) -> None:
        from .streets_ui import open_streets

        if open_streets(self.window(), self.ctx, self.my_place()):
            self.map.update()

    # ---- moving the map --------------------------------------------------------------------------
    def _home(self) -> None:
        home = self._home_place()
        if home is None:
            self.ctx.error("Set your grid locator in SETUP > STATION first.")
            return
        self.map.view(home[0], home[1], max(self.map.zoom, 10))

    def _fit(self) -> None:
        """Zoom out until everything on the map, and this station, is in view."""
        pts = [(t.lat, t.lon) for t in self.map.tracks]
        home = self._home_place()
        if home:
            pts.append(home)
        self.map.fit(pts)
