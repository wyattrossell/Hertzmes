"""Main window: status strip, navigation rail and page stack.

Everything interactive sits inside a configurable dead-border, because resistive
and rugged-tablet digitisers are least reliable in the outer few millimetres.
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                               QStackedWidget, QVBoxLayout, QWidget)

RAIL = ("RIG", "DIGI", "ALE", "MAP", "MSG", "LOG", "SAT")    # pages with a button of their own down the side, in order
RAIL_TEXT = {"MAP": "APRS"}                                  # the map page is where APRS is worked: its button says so
MORE_TEXT = {"PROP": "PROP\nPROPAGATION FORECAST", "GRID": "GRID\nSTATIONS HEARD, ON A MAP",
             "MAP": "MAP\nAPRS, SHIPS AND AIRCRAFT", "PICTURES": "PICTURES\nFAX, METEOR AND SSTV",
             "FOX": "FOX\nFIND A HIDDEN TRANSMITTER", "REPEATERS": "REPEATERS\nFIND, STORE, PROGRAM",
             "SIGNALS": "SIGNALS\nWHAT IS THIS SIGNAL?", "SCAN": "SCAN\nSIGNALS ON A WIDE WATERFALL",
             "WSPR": "WSPR\nWEAK BEACONS, ON A MAP", "SPOTS": "SPOTS\nDX CLUSTER AND PARKS",
             "CONTEST": "CONTEST\nCONTESTS, PARKS, SUMMITS", "ALE": "ALE\nFIND THE CHANNEL THAT WORKS",
             "TERRAIN": "TERRAIN\nHILLS AND LINE OF SIGHT", "PLAN": "PLAN\nCOMM PLAN (PACE)",
             "NET": "NET\nRUN A NET, ICS-309", "PROGRAM": "PROGRAM\nRADIO MEMORY CHANNELS",
             "CONTACTS": "CONTACTS\nADDRESS BOOK AND GROUPS",
             "ROTOR": "ROTOR\nTURN THE ANTENNA", "SECURE": "SECURE\nSECURED MESSAGING",
             "SETUP": "SETUP\nRADIOS, STATION, SDR"}
MORE_COLUMNS = 3
# Pages behind MORE that live in files of their own: (name, module in this package, class). One whose
# file is not there is simply not offered.
EXTRA_PAGES = (("WSPR", "pages_wspr", "WsprPage"), ("SPOTS", "pages_spots", "SpotsPage"),
               ("CONTEST", "pages_contest", "ContestPage"), ("ALE", "pages_ale", "AlePage"),
               ("TERRAIN", "pages_terrain", "TerrainPage"), ("PLAN", "pages_plan", "PlanPage"),
               ("NET", "pages_net", "NetPage"), ("PROGRAM", "pages_program", "ProgramPage"),
               ("CONTACTS", "pages_contacts", "ContactsPage"))

from .. import __version__, timesync
from . import sound_ui, theme
from .osk import OnScreenKeyboard
from .pages_digi import DigiPage
from .pages_grid import GridPage
from .pages_msg import MsgPage
from .logging_ui import LogPage
from .pages_ops import SecurePage
from .pages_prop import PropPage
from .pages_fox import FoxPage
from .pages_map import MapPage
from .pages_pictures import PicturesPage
from .pages_repeaters import RepeatersPage
from .pages_signals import SignalsPage
from .pages_rig import RigPage
from .pages_scan import ScanPage
from .pages_setup import SetupPage
from .pages_track import RotorPage, SatPage
from .time_ui import SOURCE_TAGS
from .widgets import button, label, restyle


def extra_pages(ctx) -> list:
    """The pages of EXTRA_PAGES whose files are there, made: [(name, page)]."""
    import importlib

    made = []
    for name, module, cls in EXTRA_PAGES:
        full = f"{__package__}.{module}"
        try:
            mod = importlib.import_module(full)
        except ModuleNotFoundError as e:
            if e.name != full:               # the page is there, something it needs is not: say so
                raise
            continue
        made.append((name, getattr(mod, cls)(ctx)))
    return made


class MainWindow(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"Hertzmes {__version__}")

        # ---- status strip (read-only, so it may sit close to the top edge) ----
        self.clock = label("", "status")
        self.station = label("", "status")
        self.rig_lbl = label("NO RADIO", "status")
        self.freq_lbl = label("", "status")
        self.tx_lbl = QLabel(" RX ")
        self.prot_lbl = QLabel()
        self.prot_lbl.hide()
        strip = QFrame()
        strip.setProperty("kind", "strip")
        sl = QHBoxLayout(strip)
        sl.setContentsMargins(8, 2, 8, 2)
        sl.setSpacing(16)
        sl.addWidget(self.clock)
        sl.addWidget(self.station)
        sl.addStretch(1)
        sl.addWidget(self.prot_lbl)
        sl.addWidget(self.rig_lbl)
        sl.addWidget(self.freq_lbl)
        sl.addWidget(self.tx_lbl)
        strip.setFixedHeight(26)

        ctx.logger.parent_widget = self          # owner of the QSO confirmation dialog

        # ---- pages ----
        self.rig_page = RigPage(ctx)
        self.setup_page = SetupPage(ctx)
        self.digi_page = DigiPage(ctx)
        self.scan_page = ScanPage(ctx)
        pages = [("RIG", self.rig_page), ("DIGI", self.digi_page), ("SCAN", self.scan_page),
                 ("MSG", MsgPage(ctx))]
        self.prop_page = PropPage(ctx)
        self.grid_page = GridPage(ctx)
        self.grid_page.pathRequested.connect(self._forecast_to)
        self.map_page = MapPage(ctx)
        self.pictures_page = PicturesPage(ctx)
        self.fox_page = FoxPage(ctx)
        self.repeaters_page = RepeatersPage(ctx)
        self.signals_page = SignalsPage(ctx)
        self.signals_page.scan_choice = lambda: self.scan_page.selected
        pages += [("LOG", LogPage(ctx)), ("PROP", self.prop_page), ("GRID", self.grid_page), ("MAP", self.map_page),
                  ("PICTURES", self.pictures_page), ("FOX", self.fox_page), ("REPEATERS", self.repeaters_page),
                  ("SIGNALS", self.signals_page)]
        self.extra = dict(extra_pages(ctx))      # name -> page, for the pages in files of their own
        pages += list(self.extra.items())
        pages += [("SAT", SatPage(ctx)), ("ROTOR", RotorPage(ctx)),
                  ("SECURE", SecurePage(ctx)), ("SETUP", self.setup_page)]
        # ALE has the rail button that SCAN used to have, and SCAN the tile that was ALE's: the two
        # change places in the list, which is what orders the rail and the tiles. (No ALE page file:
        # SCAN keeps its place on the rail.)
        names = [name for name, _ in pages]
        rail_names = RAIL
        if "ALE" in names:
            a, b = names.index("SCAN"), names.index("ALE")
            pages[a], pages[b] = pages[b], pages[a]
        else:
            rail_names = tuple("SCAN" if name == "ALE" else name for name in RAIL)
        self.stack = QStackedWidget()
        self.nav = QButtonGroup(self)
        rail = QVBoxLayout()
        rail.setSpacing(3)
        rail.setContentsMargins(0, 0, 0, 0)
        # A small touch screen has room for eight finger-sized buttons down its side. The pages
        # used all the time are on the rail; the rest are one tap further, behind MORE.
        self.more_page = QWidget()
        tiles = QGridLayout(self.more_page)
        tiles.setContentsMargins(0, 0, 0, 0)
        tiles.setSpacing(10)
        self.rail_buttons = []
        on_the_rail = {}
        for i, (name, page) in enumerate(pages):
            self.stack.addWidget(page)
            on_rail = name in rail_names
            b = button(RAIL_TEXT.get(name, name) if on_rail else MORE_TEXT.get(name, name),
                       "nav" if on_rail else "tile", checkable=True)
            self.nav.addButton(b, i)
            if on_rail:
                b.setFixedWidth(84)
                b.setSizePolicy(b.sizePolicy().horizontalPolicy(), b.sizePolicy().Policy.Expanding)
                on_the_rail[name] = b
            else:
                k = tiles.count()
                tiles.addWidget(b, k // MORE_COLUMNS, k % MORE_COLUMNS)
        tiles.setRowStretch(tiles.rowCount(), 1)
        for name in rail_names:                  # down the side in the order RAIL gives
            if name in on_the_rail:
                rail.addWidget(on_the_rail[name], 1)
                self.rail_buttons.append(on_the_rail[name])
        self.more_index = self.stack.addWidget(self.more_page)
        self.more_btn = button("MORE", "nav", checkable=True)
        self.more_btn.setFixedWidth(84)
        self.more_btn.setSizePolicy(self.more_btn.sizePolicy().horizontalPolicy(),
                                    self.more_btn.sizePolicy().Policy.Expanding)
        self.more_btn.clicked.connect(lambda: self.stack.setCurrentIndex(self.more_index))
        rail.addWidget(self.more_btn, 1)
        self.rail_buttons.append(self.more_btn)
        self.stack.currentChanged.connect(self._page_shown)
        # on-screen keyboard switch: off for operators using a hardware keyboard
        self.osk = OnScreenKeyboard(ctx, self)
        self.kbd_btn = button("KBD", checkable=True)
        self.kbd_btn.setFixedWidth(84)
        self.kbd_btn.setSizePolicy(self.kbd_btn.sizePolicy().horizontalPolicy(),
                                   self.kbd_btn.sizePolicy().Policy.Expanding)
        self.kbd_btn.setChecked(self.osk.enabled)
        self.kbd_btn.toggled.connect(self._kbd_toggled)
        self._kbd_toggled(self.osk.enabled)
        rail.addWidget(self.kbd_btn, 1)
        self.nav.idClicked.connect(self.stack.setCurrentIndex)
        self.nav.button(0).setChecked(True)
        self.page_index = {name: i for i, (name, _) in enumerate(pages)}
        self._secure_feature()

        body = QHBoxLayout()
        body.setSpacing(10)
        body.addLayout(rail)
        body.addWidget(self.stack, 1)

        self.root = QVBoxLayout(self)
        self.root.setSpacing(8)
        self.root.addWidget(strip)
        self.root.addLayout(body, 1)

        # ---- notification banner (overlay; tap to dismiss) ----
        self.banner = QFrame(self)
        self.banner.setProperty("kind", "banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(12, 8, 12, 8)
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        bl.addWidget(self.banner_text)
        self.banner.hide()
        self.banner.mousePressEvent = lambda _e: self.banner.hide()
        self.banner_timer = QTimer(self)
        self.banner_timer.setSingleShot(True)
        self.banner_timer.timeout.connect(self.banner.hide)

        ctx.notify.connect(self.show_banner)
        ctx.soundChoice.connect(lambda flow, was, choices: sound_ui.ask(self, ctx, flow, was, choices))
        ctx.settingsChanged.connect(self._setting)
        ctx.rig.stateChanged.connect(self._rig_state)
        ctx.rig.connectionChanged.connect(self._rig_connection)
        ctx.protectionChanged.connect(self._protection)
        self._tx = None
        self._apply_theme()
        self._apply_margin()
        self._station()
        self._show_tx(False)
        self._tick()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._settle()

    def _settle(self) -> None:
        """Sizes are only right once the theme has been applied to every widget. Without this the
        window believes that it needs more room than a small screen has: until it is first shown,
        and again after a change of theme (seen with the DIGI page's hidden panels, which made
        the window 150 px wider than a 7-inch screen)."""
        for w in [self] + self.findChildren(QWidget):
            w.ensurePolished()
        for lay in self.findChildren(QLayout):   # what the layouts worked out before that is stale
            lay.invalidate()

    def show_page(self, name: str) -> None:
        i = self.page_index[name]
        self.nav.button(i).setChecked(True)
        self.stack.setCurrentIndex(i)

    def _page_shown(self, index: int) -> None:
        """MORE is lit while its own page, or one of the pages behind it, is showing."""
        behind = index == self.more_index or self.nav.button(index) not in self.rail_buttons
        self.more_btn.setChecked(behind)
        if index == self.more_index:             # the list of pages itself: none of them is "the one showing"
            b = self.nav.checkedButton()
            if b is not None:
                self.nav.setExclusive(False)
                b.setChecked(False)
                self.nav.setExclusive(True)

    def _forecast_to(self, grid: str) -> None:
        """PATH on the GRID page: forecast the path to a station that was heard."""
        self.prop_page.set_target(grid)
        self.show_page("PROP")

    # ---- appearance -------------------------------------------------------------
    def _kbd_toggled(self, on):
        self.kbd_btn.setText("KBD ON" if on else "KBD OFF")
        self.ctx.settings.set("osk", on)
        self.osk.set_enabled(on)

    def _secure_feature(self):
        """The SECURE page exists only while secured messaging is enabled in SETUP."""
        on = self.ctx.secure_enabled
        i = self.page_index["SECURE"]
        self.nav.button(i).setVisible(on)
        if not on and self.stack.currentIndex() == i:
            self.show_page("SETUP")

    def _protection(self):
        """Always-visible indicator of what is being done to outgoing traffic."""
        mode, key = self.ctx.protect, self.ctx.protect_key
        if mode == "clear":
            self.prot_lbl.hide()
            return
        self.prot_lbl.setText(f"ENCRYPTION ON: {key}" if mode == "encrypt" else f"SIGNING: {key}")
        self.prot_lbl.setProperty("kind", "enclamp" if mode == "encrypt" else "siglamp")
        restyle(self.prot_lbl)
        self.prot_lbl.show()

    def _apply_theme(self):
        # application-wide so dialogs and the keyboard window are themed too
        QApplication.instance().setStyleSheet(theme.stylesheet(self.ctx.colors))
        self._tx = None
        self._show_tx(bool(self.ctx.rig.state.ptt))

    def _apply_margin(self):
        m = int(self.ctx.settings.get("edge_margin"))
        self.root.setContentsMargins(m, max(4, m // 2), m, m)

    def _setting(self, key):
        if key == "theme":
            self._apply_theme()
            self._settle()
        elif key == "edge_margin":
            self._apply_margin()
        elif key == "secure_enabled":
            self._secure_feature()
        elif key in ("callsign", "grid"):
            self._station()
        elif key == "fullscreen":
            self.showFullScreen() if self.ctx.settings.get("fullscreen") else self.showNormal()

    def _station(self):
        s = self.ctx.settings
        self.station.setText(f"{s.get('callsign') or 'NO CALL'}  {s.get('grid')}".strip())

    def _tick(self):
        self.clock.setText(time.strftime("%H:%M:%SZ  %d %b", time.gmtime(timesync.now())).upper()
                           + "  " + SOURCE_TAGS[timesync.clock.source])

    # ---- rig status ----------------------------------------------------------------
    def _rig_connection(self, connected, name):
        if connected:
            self.rig_lbl.setText(name.upper())
        else:
            self.rig_lbl.setText("NO RADIO" if not name else f"NO RADIO ({name})")
            self.freq_lbl.setText("")
            self._show_tx(False)

    def _rig_state(self, st):
        if st.freq:
            mode = st.mode.value if st.mode else "?"
            # in split the radio transmits somewhere other than the frequency shown
            split = ""
            if st.split:
                split = f"  SPLIT: TX {st.tx_freq / 1e6:.5f}" if st.tx_freq else "  SPLIT: TX ON OTHER VFO"
            self.freq_lbl.setText(f"{st.freq / 1e6:.5f} {mode}{split}")
            if st.split != getattr(self, "_split", False):
                self._split = st.split
                c = self.ctx.colors
                self.freq_lbl.setStyleSheet(f"color: {c['tx']}; font-weight: 700;" if st.split else "")
        self._show_tx(st.ptt)

    def _show_tx(self, tx):
        if tx == self._tx:
            return
        self._tx = tx
        c = self.ctx.colors
        if tx:
            self.tx_lbl.setText(" TX ")
            self.tx_lbl.setStyleSheet(f"background:{c['tx']}; color:#000; font-weight:700;"
                                      "border-radius:2px; padding:0 6px;")
        else:
            self.tx_lbl.setText(" RX ")
            self.tx_lbl.setStyleSheet(f"background:{c['panel2']}; color:{c['dim']};"
                                      "font-weight:700; border-radius:2px; padding:0 6px;")

    # ---- banner -----------------------------------------------------------------------
    def show_banner(self, text: str, level: str = "info"):
        self.banner.setProperty("level", level)
        restyle(self.banner)
        self.banner_text.setText(text)
        self._place_banner()
        self.banner.show()
        self.banner.raise_()
        self.banner_timer.start(8000 if level == "error" else 4000)

    def _place_banner(self):
        m = int(self.ctx.settings.get("edge_margin"))
        w = min(self.width() - 2 * m - 110, 640)
        self.banner.setFixedWidth(max(240, w))
        self.banner.adjustSize()
        self.banner.move((self.width() - self.banner.width()) // 2 + 40,
                         self.height() - self.banner.height() - m - 8)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.banner.isVisible():
            self._place_banner()

    def closeEvent(self, e):
        self.osk.close()
        self.ctx.shutdown()
        super().closeEvent(e)
