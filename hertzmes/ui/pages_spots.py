"""SPOTS page: what other operators say they are hearing right now (the DX cluster) and who is
on the air from a park (Parks on the Air), as a list to filter, tune to and log from. The same
spots are named on the RIG page's waterfall (the band map).

Everything here is off until it is switched on. CLUSTER logs in to a cluster node over the
internet with the station callsign: the first time, and for every new node, a notice says what
is sent and where. PARKS reads a public list and sends nothing about the operator. SUMMITS only
explains why Summits on the Air's own list is not read (`cluster.SOTA_WHY`). Nothing is ever
sent to the cluster but the callsign: this page cannot spot a station."""

from __future__ import annotations

import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from .. import cluster, logbook
from ..cluster import CLUSTER, DX, PARK, POTA, SOTA, SUMMIT
from ..geo import band_for
from ..rig import Mode
from .widgets import TouchCombo, button, confirm, field, label, show_text, touch_scroll

RADIO = "radio"                 # the band filter that follows the radio
SIDE_W = 230
LINE_CHARS = 54                 # letters that fit one line of the list at 853 px
REFRESH_MS = 20_000             # how often old spots are taken out while something is on
ALERT_WAIT_MS = 1500            # spots that arrive together are told in one banner
NOTHING_ON = ("Nothing is switched on.\nCLUSTER brings what other operators report hearing, PARKS the stations "
              "on the air from parks.\nBoth need the internet.")


def notice(call: str, addr: str) -> str:
    """What the operator is told before the cluster is first switched on for a node."""
    return (f"The DX cluster is a network of volunteer-run computers that pass on who is hearing whom. To read it, "
            f"Hertzmes connects to the node {addr} over the internet and logs in there with your callsign {call}: "
            f"the people who run that node see your callsign and your internet address, as with any program that "
            f"uses the cluster. Nodes expect your real callsign.\n\nNothing else is sent: Hertzmes only listens. It "
            f"sends no spots and no commands.")


class SpotsPage(QWidget):
    woken = Signal()                             # from the cluster's and the lists' threads: something is waiting

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.hub = cluster.hub(ctx)              # made here if the RIG page has not: it connects to nothing
        self.store = self.hub.store
        self.rows: list = []                     # the spots in the list now
        self._dirty = True
        self._radio_band = ""
        self._alerts: list = []

        # ---- the list and what it is narrowed to --------------------------------------------------
        self.band = TouchCombo()
        self.band.addItem("ALL BANDS", "")
        self.band.addItem("RADIO'S BAND", RADIO)
        for name in cluster.band_names():
            self.band.addItem(name.upper(), name)
        self.kind = TouchCombo()
        for text, value in (("ALL KINDS", ""), ("DX", DX), ("PARKS", PARK), ("SUMMITS", SUMMIT)):
            self.kind.addItem(text, value)
        self.age = TouchCombo()
        for text, value in (("15 MIN", 15), ("30 MIN", 30), ("1 HOUR", 60)):
            self.age.addItem(text, value)
        self.band.select_data(self._get("spots_band"))
        self.kind.select_data(self._get("spots_kind"))
        self.age.select_data(int(self._get("spots_age_min") or 30))
        for box, key in ((self.band, "spots_band"), (self.kind, "spots_kind"), (self.age, "spots_age_min")):
            box.activated.connect(lambda _i, box=box, key=key: self._filter(key, box.currentData()))
        self.needed_btn = button("NEEDED", checkable=True)       # only the spots marked NEW COUNTRY or NEW BAND
        self.needed_btn.setFixedWidth(88)
        self.needed_btn.setChecked(bool(self._get("spots_needed")))
        self.needed_btn.clicked.connect(lambda on: self._filter("spots_needed", bool(on)))
        filters = QHBoxLayout()
        filters.setSpacing(6)
        for box in (self.band, self.kind, self.age):
            box.setMinimumContentsLength(4)        # narrow enough for a 7-inch screen; the list that drops down is wider
            filters.addWidget(box, 1)
        filters.addWidget(self.needed_btn)
        self.list = QListWidget()
        self.list.setObjectName("decodes")       # one-width letters, so the columns line up
        self.list.setWordWrap(True)
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(lambda _row: self._show_detail())
        self.list.itemDoubleClicked.connect(lambda _item: self.tune())
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(filters)
        left.addWidget(self.list, 1)

        # ---- the switches, where the cluster is, and what is going on -------------------------------
        self.cluster_btn = button("CLUSTER", checkable=True)
        self.parks_btn = button("PARKS", checkable=True)
        self.summits_btn = button("SUMMITS", checkable=True)
        self.alert_btn = button("ALERT", checkable=True)
        self.cluster_btn.clicked.connect(self._cluster_clicked)
        self.parks_btn.clicked.connect(self._parks_clicked)
        self.summits_btn.clicked.connect(self._summits_clicked)
        self.alert_btn.clicked.connect(self._alert_clicked)
        switches = QHBoxLayout()
        switches.setSpacing(6)
        switches.addWidget(self.cluster_btn)
        switches.addWidget(self.parks_btn)
        more = QHBoxLayout()
        more.setSpacing(6)
        more.addWidget(self.summits_btn)
        more.addWidget(self.alert_btn)
        self.addr = QLineEdit(str(self._get("cluster_addr") or cluster.ADDR))
        self.addr.setPlaceholderText(cluster.ADDR)
        self.addr.returnPressed.connect(self._addr_entered)
        self.state = label("", "note")
        self.state.setWordWrap(True)
        self.state.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.state.setMinimumHeight(64)
        self.detail = label("", "status")
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail.setMinimumHeight(40)
        self.tune_btn = button("TUNE", "primary", on_click=self.tune)
        self.station_btn = button("STATION", on_click=self.station)
        self.log_btn = button("LOG IT", on_click=self.log_it)
        acts = QHBoxLayout()
        acts.setSpacing(6)
        acts.addWidget(self.station_btn)
        acts.addWidget(self.log_btn)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.setContentsMargins(0, 0, 0, 0)
        side.addLayout(switches)
        side.addLayout(more)
        side.addLayout(field("CLUSTER NODE (NAME:PORT)", self.addr))
        side.addWidget(self.state)
        side.addWidget(self.detail, 1)
        side.addWidget(self.tune_btn)
        side.addLayout(acts)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(SIDE_W)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(sw)

        # ---- what keeps it up to date -------------------------------------------------------------------
        self._fill_timer = QTimer(self)
        self._fill_timer.setSingleShot(True)
        self._fill_timer.setInterval(250)        # spots that arrive together are drawn once
        self._fill_timer.timeout.connect(self._fill)
        self._refresh = QTimer(self)
        self._refresh.setInterval(REFRESH_MS)
        self._refresh.timeout.connect(self._tick)
        self._alert_timer = QTimer(self)
        self._alert_timer.setSingleShot(True)
        self._alert_timer.setInterval(ALERT_WAIT_MS)
        self._alert_timer.timeout.connect(self._tell_alerts)
        self.woken.connect(self._drain)
        self.hub.wake = self.woken.emit          # called on the threads: a signal carries the word across
        self.store.listeners.append(self._store_changed)
        ctx.logger.changed.connect(self.hub.remark)          # a contact saved: what is still needed has changed
        ctx.nicknamesChanged.connect(self._later)
        ctx.settingsChanged.connect(self._setting)
        ctx.rig.stateChanged.connect(self._rig_state)
        self._show_switches()
        self._say()

    # ---- settings ----------------------------------------------------------------------------------
    def _get(self, key: str):
        return cluster.setting(self.ctx.settings, key)

    def _filter(self, key: str, value) -> None:
        self.ctx.settings.set(key, value)
        self._fill()

    def _setting(self, key: str) -> None:
        if key == "theme":
            self._fill()                         # the marks' colour is the theme's
        elif key == "callsign" and self._get("cluster_on"):
            self._apply()                        # the connection is under the callsign: made again under the new one

    def _show_switches(self) -> None:
        self.cluster_btn.setChecked(bool(self._get("cluster_on")))
        self.parks_btn.setChecked(bool(self._get("pota_spots")))
        self.summits_btn.setChecked(bool(self._get("sota_spots")) and bool(self._get("sota_url")))
        self.alert_btn.setChecked(bool(self._get("cluster_alert")))

    # ---- the switches --------------------------------------------------------------------------------
    def _apply(self) -> None:
        """Start and stop what the settings say (this is what connects, never the page being made)."""
        cluster.apply(self.ctx)
        self._drain()
        self._refresh.start() if self.hub.active else self._refresh.stop()
        self._show_switches()
        self._say()
        self._fill()

    def _typed_addr(self) -> str | None:
        """The node in the box, tidied ("name:port"), or None with a banner when it is not an address."""
        try:
            host, port = cluster.parse_addr(self.addr.text())
        except ValueError as problem:
            self.ctx.error(str(problem)[:1].upper() + str(problem)[1:])
            return None
        text = f"{host}:{port}"
        self.addr.setText(text)
        return text

    def _cluster_clicked(self) -> None:
        if self._get("cluster_on"):
            self.ctx.set("cluster_on", False)
            self._apply()
            return
        self.cluster_btn.setChecked(False)       # not on until everything below has been passed
        addr = self._typed_addr()
        if addr is None:
            return
        try:
            call = cluster.login_callsign(self.ctx.settings.get("callsign") or "")
        except ValueError as problem:
            self.ctx.error(str(problem)[:1].upper() + str(problem)[1:] + ".")
            return
        if self._get("cluster_told") != addr:    # said once for each node
            if not confirm(self.window(), notice(call, addr), "SWITCH ON", danger=False, title="DX CLUSTER", width=560):
                return
            self.ctx.set("cluster_told", addr)
        self.ctx.set("cluster_addr", addr)
        self.ctx.set("cluster_on", True)
        self._apply()

    def _addr_entered(self) -> None:
        """ENTER in the node box: kept; if the cluster is on, it moves to that node (with the notice)."""
        addr = self._typed_addr()
        if addr is None or addr == self._get("cluster_addr"):
            return
        was_on = bool(self._get("cluster_on"))
        if was_on:
            self.ctx.set("cluster_on", False)
            self._apply()
        self.ctx.set("cluster_addr", addr)
        if was_on:
            self._cluster_clicked()
        else:
            self.ctx.info(f"The DX cluster node is now {addr}. CLUSTER connects to it.")

    def _parks_clicked(self) -> None:
        on = not self._get("pota_spots")
        self.ctx.set("pota_spots", on)
        if on:
            self.ctx.info("PARKS reads the public list of Parks on the Air activations (api.pota.app) every two "
                          "minutes. Nothing about you is sent.")
        self._apply()

    def _summits_clicked(self) -> None:
        if not self._get("sota_url"):            # as the program stands: its list may not be read
            self.summits_btn.setChecked(False)
            show_text(self.window(), "SUMMITS", cluster.SOTA_WHY)
            return
        self.ctx.set("sota_spots", not self._get("sota_spots"))
        self._apply()

    def _alert_clicked(self) -> None:
        on = not self._get("cluster_alert")
        self.ctx.set("cluster_alert", on)
        self.alert_btn.setChecked(on)
        self.ctx.info("ALERT is on: a banner and a sound when a station is spotted in a country your log does not "
                      "have (each station once an hour at most). The sound is the one chosen for NEW COUNTRY."
                      if on else "ALERT is off.")

    # ---- from the threads, and the clock --------------------------------------------------------------
    def _drain(self) -> None:
        fresh = self.hub.drain()
        if fresh and self._get("cluster_alert"):
            due = self.hub.due_alerts(fresh)
            if due:
                self._alerts.extend(due)
                if not self._alert_timer.isActive():
                    self._alert_timer.start()
        if self.hub.active and not self._refresh.isActive():
            self._refresh.start()                # switched on at program start, before this page was looked at
        self._say()

    def _tell_alerts(self) -> None:
        due, self._alerts = self._alerts, []
        if due:
            self.ctx.play_alert("dxcc")
            self.ctx.info(cluster.alert_text(due))

    def _tick(self) -> None:
        self.store.prune()
        self._drain()
        if not self.hub.active:
            self._refresh.stop()
        self._later()                            # the age filter moves on even when nothing arrives

    def _store_changed(self, _changed, _removed) -> None:
        self._later()

    def _later(self) -> None:
        self._dirty = True
        if self.isVisible() and not self._fill_timer.isActive():
            self._fill_timer.start()

    def _rig_state(self, st) -> None:
        band = band_for(st.freq) if self.ctx.rig.connected else ""
        if band != self._radio_band:
            self._radio_band = band
            if self.band.currentData() == RADIO:
                self._later()

    def showEvent(self, e):
        super().showEvent(e)
        self._show_switches()
        self._drain()
        self._fill()

    # ---- what is shown ------------------------------------------------------------------------------------
    def _say(self) -> None:
        hub = self.hub
        text = hub.state[CLUSTER]
        if hub.client is not None and hub.client.connected:
            text += f", {hub.client.count} spot{'' if hub.client.count == 1 else 's'} heard"
        lines = ["CLUSTER: " + text, "PARKS: " + hub.state[POTA],
                 "SUMMITS: " + (hub.state[SOTA] if self._get("sota_url") else "not read (tap SUMMITS for why)")]
        self.state.setText("\n".join(lines))

    def filters(self) -> dict:
        band = self.band.currentData() or ""
        if band == RADIO:
            band = self._radio_band or "none"    # no radio, or between bands: nothing is on "its band"
        return {"band": band, "kind": self.kind.currentData() or "", "max_age_s": 60.0 * int(self.age.currentData() or 30),
                "needed_only": self.needed_btn.isChecked()}

    def line(self, s) -> str:
        """A spot as its two lines in the list."""
        who = self.ctx.nicknames.named(s.call)
        first = f"{time.strftime('%H%M', time.gmtime(s.when))}Z {s.khz:>9} {who:<20.20} {s.mode_text:<5.5} {s.needed}"
        said = s.ref and s.ref in s.comment.upper()      # the comment names the park or summit itself
        about = " ".join(x for x in ("" if said else s.ref, s.ref_name) if x)
        if s.kind != DX:
            about = ("PARK " if s.kind == PARK else "SUMMIT ") + about
        second = "  ".join(x for x in (s.country, about.strip(), s.comment) if x)
        return first.rstrip() + "\n      " + (second[:LINE_CHARS - 9] + "..." if len(second) > LINE_CHARS - 6 else second)

    def _fill(self) -> None:
        self._dirty = False
        chosen = self.chosen()
        keep = chosen.key if chosen is not None else None
        self.rows = self.store.select(**self.filters())
        mark = QColor(self.ctx.colors["accent"])
        self.list.blockSignals(True)
        self.list.clear()
        for s in self.rows:
            item = QListWidgetItem(self.line(s))
            item.setSizeHint(QSize(0, 46))       # two lines, and room for a finger
            if s.needed:
                item.setForeground(mark)
            self.list.addItem(item)
        if not self.rows:
            n = len(self.store)
            item = QListWidgetItem(NOTHING_ON if not self.hub.active and not n else
                                   f"None of the {n} spots held passes the boxes above (band, kind, age, NEEDED)." if n else
                                   "No spots yet. They appear here as they come in.")
            item.setFlags(Qt.NoItemFlags)
            item.setSizeHint(QSize(0, 120))
            self.list.addItem(item)
        row = next((i for i, s in enumerate(self.rows) if s.key == keep), -1)
        self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self._show_detail()

    def chosen(self):
        row = self.list.currentRow()
        return self.rows[row] if 0 <= row < len(self.rows) and self.list.selectedItems() else None

    def _show_detail(self) -> None:
        s = self.chosen()
        if s is None:
            self.detail.setText(f"{len(self.rows)} of {len(self.store)} spots shown. Tap one, then TUNE, STATION "
                                "or LOG IT." if self.rows else "")
            return
        age = max(0, int((self.hub.now() - s.when) // 60))
        lines = [f"{self.ctx.nicknames.named(s.call)}  {s.khz} kHz" + (f"  {s.mode_text}" if s.mode else "")]
        if s.guess and s.mode:
            lines.append("(the mode is a guess from the place in the band)")
        if s.country:
            lines.append(s.country + (f": {s.needed}" if s.needed else ""))
        if s.ref or s.kind != DX:
            lines.append(("PARK " if s.kind == PARK else "SUMMIT ") + " ".join(x for x in (s.ref, s.ref_name) if x))
        if s.comment:
            lines.append(s.comment)
        lines.append(f"{age} min ago" + (f", from {s.spotter}" if s.spotter else ""))
        self.detail.setText("\n".join(lines))

    # ---- a spot chosen ----------------------------------------------------------------------------------------
    def _need_one(self):
        s = self.chosen()
        if s is None:
            self.ctx.error("Tap a spot in the list first.")
        return s

    def tune(self) -> None:
        """The radio to the spot: frequency and likely mode by CAT; a radio tuned by hand is told where."""
        s = self._need_one()
        if s is None:
            return
        rig, mode = self.ctx.rig, cluster.rig_mode(s)
        where = f"{self.ctx.nicknames.named(s.call)} on {s.khz} kHz" + (f" {s.mode_text}" if s.mode else "")
        if not rig.connected:
            self.ctx.error(f"No radio is connected (RIG page). {where}.")
            return
        rig.set_freq(s.freq)
        if not rig.cat:
            self.ctx.info(f"TUNE THE RADIO BY HAND: {where}. This radio has no CAT, so the frequency is only noted.")
            return
        if mode:
            rig.set_mode(Mode(mode))
        self.ctx.info(f"Tuned to {where}." + ("" if mode else " The mode is not known: the radio's was left alone."))

    def station(self) -> None:
        s = self._need_one()
        if s is not None:
            self.ctx.callbook.show(self.window(), s.call)

    def log_it(self) -> None:
        """Offer the contact for the log, through the usual check-and-save window."""
        s = self._need_one()
        if s is None:
            return
        st = self.ctx.rig.state
        mode = cluster.log_mode(s) or (logbook.log_mode_for(st.mode.value) if self.ctx.rig.connected and st.mode else "") \
            or "SSB"
        extra, notes = {}, ""
        if s.ref and s.kind in (PARK, SUMMIT):
            sig, key = ("POTA", "pota_ref") if s.kind == PARK else ("SOTA", "sota_ref")
            want = {"sig": sig, "sig_info": s.ref, key: s.ref}
            extra = {k: v for k, v in want.items() if k in logbook.EXTRA}       # only what the log can keep
            if key not in extra:
                notes = f"{sig} {s.ref}"
        self.ctx.logger.propose(logbook.Qso(s.call, int(s.freq), mode, notes=notes, extra=extra),
                                "FROM A SPOT: CHECK AND SAVE")
