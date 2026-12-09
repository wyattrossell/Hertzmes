"""Logging: the QSO confirmation dialog, the LOG page, ADIF export, and online logbooks."""

from __future__ import annotations

import calendar
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QGridLayout, QHBoxLayout,
                               QHeaderView, QLineEdit, QListWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import bandplan, logsync, lotw, timesync
from ..geo import band_for
from ..logbook import LOG_MODES, Qso, log_mode_for
from .bandplan_ui import BandPlanDialog
from .callbook import NicknamesDialog
from .widgets import SMeter, TouchCombo, button, confirm, field, label, touch_scroll


# ==========================================================================
class QsoDialog(QDialog):
    """Review, correct and save one contact."""

    saved = Signal(object)                 # Qso

    def __init__(self, parent, qso: Qso, title: str, save_text: str = "SAVE TO LOG", ctx=None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.qso = qso
        self.ctx = ctx
        self.extra = dict(qso.extra or {})       # zones, state, QSL route...: carried, not all shown
        self._auto: dict = {}                    # what a lookup put into which field
        self._asked = ""
        t = time.gmtime(qso.ts or timesync.now())
        self.call = QLineEdit(qso.call)
        self.call.setMaxLength(14)
        self.when = QLineEdit(time.strftime("%Y-%m-%d %H:%M", t))
        self.when.setMaxLength(16)
        self.mhz = QLineEdit(f"{qso.freq / 1e6:.6f}" if qso.freq else "")
        self.mode = TouchCombo(LOG_MODES)
        if not self.mode.select_data(qso.mode):
            self.mode.addItem(qso.mode, qso.mode)
            self.mode.select_data(qso.mode)
        self.sent = QLineEdit(qso.rst_sent)
        self.rcvd = QLineEdit(qso.rst_rcvd)
        self.grid = QLineEdit(qso.grid)
        self.grid.setMaxLength(8)
        self.name = QLineEdit(qso.name)
        self.notes = QLineEdit(qso.notes)
        self.qth = QLineEdit(self.extra.get("qth", ""))
        self.country = QLineEdit(self.extra.get("country", ""))
        self.problem = label("", "note")
        self.found = label("", "note")           # what the callbook said
        self.found.setWordWrap(True)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        g.addLayout(field("CALLSIGN", self.call), 0, 0)
        g.addLayout(field("DATE AND TIME (UTC)", self.when), 0, 1)
        g.addLayout(field("FREQUENCY MHz", self.mhz), 0, 2)
        g.addLayout(field("MODE", self.mode), 0, 3)
        g.addLayout(field("REPORT SENT", self.sent), 1, 0)
        g.addLayout(field("REPORT RECEIVED", self.rcvd), 1, 1)
        g.addLayout(field("GRID", self.grid), 1, 2)
        g.addLayout(field("NAME", self.name), 1, 3)
        g.addLayout(field("QTH", self.qth), 2, 0)
        g.addLayout(field("COUNTRY", self.country), 2, 1)
        g.addLayout(field("NOTES", self.notes), 2, 2, 1, 2)
        row = QHBoxLayout()
        row.addWidget(button("DISCARD", on_click=self.reject))
        self.lookup_btn = button("LOOK UP", on_click=lambda: self.look_up(fresh=True))
        row.addWidget(self.lookup_btn)
        row.addWidget(button(save_text, "primary", on_click=self._save))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label(title, "title"))
        lay.addLayout(g)
        lay.addWidget(self.found)
        lay.addWidget(self.problem)
        lay.addLayout(row)
        host = parent.window() if parent else None
        self.setMinimumWidth(min(720, host.width() - 40) if host else 640)
        for w in (self.call, self.when, self.mhz, self.sent, self.rcvd, self.grid, self.name,
                  self.notes, self.qth, self.country):
            w.returnPressed.connect(self._save)
        if ctx is not None:
            ctx.callbook.result.connect(self._looked_up)
            self.call.editingFinished.connect(self._call_edited)
            self._found("")                      # whether the station uses LoTW is known without asking anyone
            # a new contact is filled in from the callbook straight away; one being edited
            # is left as it was saved unless LOOK UP is pressed
            if qso.id is None and qso.call.strip() and ctx.callbook.available():
                self.look_up()

    # ---- callbook ------------------------------------------------------------------------
    def _found(self, text: str) -> None:
        """Show what a lookup said, followed by whether the station uses LoTW."""
        call = self.call.text().strip()
        uses = self.ctx.lotw_text(call) if self.ctx is not None and call else ""
        nick = self.ctx.nicknames.get(call) if self.ctx is not None and call else ""
        self.found.setText("   ".join(x for x in (f"Nickname: {nick}" if nick else "", text,
                                                  uses[:1].upper() + uses[1:] if uses else "") if x))

    def _call_edited(self) -> None:
        """A nickname typed in place of the callsign becomes the callsign it stands for."""
        typed = self.call.text().strip()
        call = self.ctx.nicknames.resolve(typed) if self.ctx is not None else typed
        if call != typed:
            self.call.setText(call)
        if self.ctx is not None and not self._asked:
            self._found("")

    def look_up(self, fresh: bool = False) -> None:
        if self.ctx is None:
            return
        self._call_edited()
        call = self.call.text().strip().upper()
        if not call:
            self.found.setText("Enter the callsign first.")
            return
        if not self.ctx.callbook.available():
            self.found.setText(self.ctx.callbook.why_not())
            return
        self._asked = call
        self.found.setText(f"Looking up {call} on HamQTH...")
        self.ctx.callbook.request(call, fresh)

    def _put(self, edit: QLineEdit, value: str) -> None:
        """Fill a field from the callbook unless the operator (or the radio) has put something there."""
        current = edit.text().strip()
        if value and (not current or current == self._auto.get(edit)):
            edit.setText(value)
            self._auto[edit] = value

    def _looked_up(self, call: str, station, problem: str) -> None:
        try:
            if call != self._asked:
                return
            if problem:
                self.found.setText(problem)
                return
            if station is None:
                self._found(f"HamQTH has no entry for {call}: fill in what you know.")
                return
            self._put(self.name, station.first_name)
            self._put(self.qth, station.qth)
            self._put(self.country, station.country)
            heard = self.grid.text().strip().upper()
            book = station.grid
            # a locator heard on the air is kept; the callbook's only fills a gap or adds precision
            if book and (not heard or heard == str(self._auto.get(self.grid, "")).upper()
                         or (len(heard) == 4 and len(book) > 4 and book.upper().startswith(heard))):
                self.grid.setText(book[:4].upper() + book[4:].lower())
                self._auto[self.grid] = self.grid.text()
            for key in ("state", "cnty", "dxcc", "cqz", "ituz", "cont", "iota", "qsl_via"):
                self.extra.pop(key, None)
            self.extra.update({k: v for k, v in station.extra().items() if k not in ("qth", "country")})
            bits = [f"CQ {station.cq}" if station.cq else "", f"ITU {station.itu}" if station.itu else "",
                    station.continent, station.state, f"IOTA {station.iota}" if station.iota else ""]
            qsl = station.qsl_text()
            self._found("HamQTH: " + "  ".join(b for b in bits if b) + (f"   QSL: {qsl}" if qsl else ""))
        except RuntimeError:                         # the window closed while the answer was on its way
            pass

    def result_qso(self) -> Qso | None:
        """The edited contact, or None (with self.problem set) if something is invalid."""
        self._call_edited()
        call = self.call.text().strip().upper()
        if not call:
            self.problem.setText("Enter the other station's callsign.")
            return None
        try:
            ts = calendar.timegm(time.strptime(self.when.text().strip(), "%Y-%m-%d %H:%M"))
        except ValueError:
            self.problem.setText("Date and time must look like 2026-11-21 17:45 (UTC).")
            return None
        if ts > timesync.now() + 600:
            self.problem.setText("That date and time is in the future.")
            return None
        try:
            freq = int(round(float(self.mhz.text().strip().replace(",", ".")) * 1e6))
        except ValueError:
            freq = 0
        if not 100_000 <= freq <= 250_000_000_000:
            self.problem.setText("Enter the frequency in MHz, for example 14.074.")
            return None
        # keep the original seconds if the minute was not changed
        if self.qso.ts and abs(self.qso.ts - ts) < 60:
            ts = self.qso.ts
        extra = dict(self.extra)
        extra["qth"], extra["country"] = self.qth.text().strip(), self.country.text().strip()
        return Qso(call, freq, self.mode.currentData(), self.sent.text(), self.rcvd.text(),
                   self.grid.text(), self.name.text(), self.notes.text(), ts, self.qso.id, extra)

    def _save(self):
        q = self.result_qso()
        if q is not None:
            self.saved.emit(q)
            self.accept()


# ==========================================================================
class LogCoordinator(QObject):
    """Everything that writes to the logbook goes through here: proposals from the
    operating modes (shown for confirmation), edits, and uploads to online logbooks."""

    changed = Signal()                       # log contents or upload marks changed
    confirmationsDone = Signal(str, bool)    # what asking LoTW for confirmations came to; True if it worked
    _uploaded = Signal(object)               # [(service key, qso id, Result | None)] from worker
    _confirmed = Signal(object, str, bool)   # lotw.Report or None, the problem, quiet (from worker)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.parent_widget: QWidget | None = None
        self._queue: list[tuple[Qso, str]] = []
        self._dlg: QsoDialog | None = None
        self._busy = False
        self._again = False
        self._asking_lotw = False
        self._uploaded.connect(self._store_results)
        self._confirmed.connect(self._apply_confirmations)

    # ---- LoTW confirmations ----------------------------------------------------------
    def lotw_ready(self) -> bool:
        """True when the LoTW website login is saved, so confirmations can be asked for."""
        cfg = self.services().get("lotw") or {}
        return bool(cfg.get("user") and cfg.get("web_password"))

    def fetch_confirmations(self, quiet: bool = False) -> bool:
        """Ask LoTW which contacts it has confirmed since the last time. The answer arrives as
        confirmationsDone (and as a message, unless quiet and there is nothing new)."""
        if not self.lotw_ready():
            text = "Save your LoTW user name and website password first (LOG > ACCOUNTS > LoTW)."
            if not quiet:
                self.confirmationsDone.emit(text, False)
                self.ctx.error(text)
            return False
        if self._asking_lotw:
            return True
        self._asking_lotw = True
        cfg = self.services()["lotw"]
        since = self.ctx.settings.get("lotw_last_qsl") or ""

        def work():
            try:
                self._confirmed.emit(lotw.fetch_confirmations(cfg["user"], cfg["web_password"], since,
                                                              cfg.get("report_url") or ""), "", quiet)
            except lotw.LotwError as e:
                self._confirmed.emit(None, str(e), quiet)
            except Exception as e:               # a surprise must not leave "asking" set for ever
                self._confirmed.emit(None, f"reading LoTW's answer failed: {e!r}", quiet)

        threading.Thread(target=work, name="lotw-confirmations", daemon=True).start()
        return True

    def _apply_confirmations(self, report, problem: str, quiet: bool) -> None:
        self._asking_lotw = False
        self.ctx.settings.set("lotw_checked", timesync.now())    # asked today, whatever came of it
        if report is None:
            self.confirmationsDone.emit(problem, False)
            self.ctx.error(problem)                              # also when quiet: a wrong password should not hide
            return
        done = lotw.apply(self.ctx.log, report)
        if report.last_qsl:
            self.ctx.settings.set("lotw_last_qsl", report.last_qsl)
        if done.new or done.filled:
            self.changed.emit()
        if done.new:
            names = ", ".join(f"{q.call} {band_for(q.freq)}" for q in done.new[:4])
            more = f" and {len(done.new) - 4} more" if len(done.new) > 4 else ""
            text = (f"LoTW has confirmed {len(done.new)} contact{'' if len(done.new) == 1 else 's'}: "
                    f"{names}{more}.")
        else:
            text = "LoTW has no new confirmations."
        if done.unmatched:
            text += (f" ({done.unmatched} confirmation{' is' if done.unmatched == 1 else 's are'} for "
                     "contacts that are not in this log.)")
        self.confirmationsDone.emit(text, True)
        if done.new or not quiet:
            self.ctx.info(text)

    # ---- confirm and save -------------------------------------------------------
    def propose(self, qso: Qso, title: str = "CONTACT COMPLETE: CHECK AND SAVE") -> None:
        """Offer a contact for logging. Nothing is stored until the operator saves."""
        self._queue.append((qso, title))
        self._next()

    def _next(self) -> None:
        if self._dlg is not None or not self._queue:
            return
        qso, title = self._queue.pop(0)
        dlg = QsoDialog(self.parent_widget, qso, title, "SAVE CHANGES" if qso.id else "SAVE TO LOG", self.ctx)
        self._dlg = dlg
        dlg.saved.connect(self._save)
        dlg.finished.connect(self._closed)
        dlg.open()                               # does not block: the radio keeps running

    def _closed(self, _result) -> None:
        self._dlg = None
        self._next()

    def _save(self, qso: Qso) -> None:
        new = qso.id is None
        if not new:
            # HamQTH keeps one record per contact: a correction replaces it there rather than
            # adding a second one beside it, so remember what HamQTH has
            old = self.ctx.log.get(qso.id)
            if old is not None and self.ctx.log.upload_marks(sent_only=True).get(qso.id, {}).get("hamqth"):
                logsync.hamqth_replaces(old)
        try:
            qso_id = self.ctx.log.save(qso)
        except ValueError as e:
            self.ctx.error(f"Not logged: {e}")
            return
        self.changed.emit()
        self.ctx.info(f"{'Logged' if new else 'Updated'} {qso.call.upper()}.")
        auto = [k for k, c in self.services().items() if c["enabled"] and c.get("auto")]
        if auto:
            self.upload(only=[qso_id], services=auto, quiet=True)

    # ---- online logbook accounts ---------------------------------------------------
    def services(self) -> dict[str, dict]:
        """service key -> settings merged with stored secrets, plus 'enabled' and 'auto'."""
        stored = self.ctx.settings.get("log_services") or {}
        out = {}
        for key, svc in logsync.SERVICES.items():
            cfg = dict(stored.get(key) or {})
            for f in svc.fields:
                if f.secret:
                    cfg[f.key] = self.ctx.secrets.get(f"log.{key}.{f.key}")
                else:
                    cfg.setdefault(f.key, "")
            cfg["enabled"] = bool(cfg.get("enabled")) and logsync.configured(svc, cfg)
            out[key] = cfg
        return out

    def save_service(self, key: str, values: dict, enabled: bool, auto: bool, lookup: bool | None = None) -> None:
        svc = logsync.SERVICES[key]
        stored = dict(self.ctx.settings.get("log_services") or {})
        plain = dict(stored.get(key) or {})          # keeps settings that have no box of their own
        plain.update({"enabled": enabled, "auto": auto})
        if lookup is not None:
            plain["lookup"] = bool(lookup)
        for f in svc.fields:
            if f.secret:
                self.ctx.secrets.set(f"log.{key}.{f.key}", values.get(f.key, ""))
            else:
                plain[f.key] = values.get(f.key, "").strip()
        stored[key] = plain
        self.ctx.settings.set("log_services", stored)
        self.changed.emit()

    # ---- upload ----------------------------------------------------------------------
    def pending_counts(self) -> dict[str, int]:
        return {k: len(self.ctx.log.pending(k)) for k, c in self.services().items() if c["enabled"]}

    def upload(self, only: list[int] | None = None, services: list[str] | None = None,
               quiet: bool = False) -> bool:
        """Send QSOs not yet accepted by each enabled service. Returns False if there
        was nothing to do. Runs in the background; results arrive as notifications."""
        if self._busy:
            self._again = True
            return True
        s = self.ctx.settings
        my_call, my_grid = s.get("callsign") or "", s.get("grid") or ""
        jobs = []
        for key, cfg in self.services().items():
            if not cfg["enabled"] or (services is not None and key not in services):
                continue
            qsos = [q for q in self.ctx.log.pending(key) if only is None or q.id in only]
            if qsos:
                jobs.append((key, cfg, qsos))
        if not jobs:
            if not quiet:
                self.ctx.info("Nothing to upload: every enabled logbook is up to date."
                              if any(c["enabled"] for c in self.services().values())
                              else "No online logbook is set up yet. Tap ACCOUNTS.")
            return False
        if not my_call:
            self.ctx.error("Set your callsign in SETUP > STATION before uploading.")
            return False
        self._busy, self._quiet = True, quiet
        if not quiet:
            self.ctx.info("Uploading " + ", ".join(
                f"{len(q)} to {logsync.SERVICES[k].name}" for k, _, q in jobs) + "...")

        def work():
            results = []
            for key, cfg, qsos in jobs:
                try:
                    res = logsync.upload(key, cfg, qsos, my_call, my_grid)
                except Exception as e:           # a bug must not leave the uploader stuck
                    res = [logsync.Result(False, f"internal error: {e!r}", stop=True)]
                results += [(key, q.id, r) for q, r in zip(qsos, res)]
            self._uploaded.emit(results)

        threading.Thread(target=work, name="log-upload", daemon=True).start()
        return True

    def _store_results(self, results) -> None:
        self._busy = False
        summary: dict[str, list] = {}
        for key, qso_id, r in results:
            entry = summary.setdefault(key, [0, 0, 0, ""])       # sent, failed, not tried, why
            if r is None:
                entry[2] += 1
                continue
            if self.ctx.log.get(qso_id) is not None:
                self.ctx.log.set_upload(qso_id, key, r.ok, r.detail)
            entry[0 if r.ok else 1] += 1
            if not r.ok and not entry[3]:
                entry[3] = r.detail
        self.changed.emit()
        lines, bad = [], False
        for key, (sent, failed, skipped, why) in summary.items():
            text = f"{logsync.SERVICES[key].name}: {sent} sent"
            if failed:
                text += f", {failed} failed ({why})"
                bad = True
            if skipped:
                text += f", {skipped} not sent"
                bad = bad or bool(why)
                if not failed and logsync.SERVICES[key].batch_limit:
                    text += " (this service limits how many go at once; upload the rest again " \
                            "later or by ADIF file)"
            lines.append(text)
        if bad:
            self.ctx.error("  ".join(lines))
        elif not self._quiet:
            self.ctx.info("  ".join(lines))
        if self._again:
            self._again = False
            self.upload(quiet=True)


# ==========================================================================
class AccountsDialog(QDialog):
    """Account details for each online logbook."""

    _tested = Signal(object)

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.keys = list(logsync.SERVICES)
        self.list = QListWidget()
        self.list.setFixedWidth(200)
        touch_scroll(self.list)
        self.help = label("", "note")
        self.help.setWordWrap(True)
        self.help.setAlignment(Qt.AlignTop)
        self.form = QGridLayout()
        self.form.setHorizontalSpacing(8)
        self.form.setVerticalSpacing(6)
        self.edits: dict[str, QLineEdit] = {}
        self.enabled = button("UPLOADS OFF", checkable=True)
        self.enabled.toggled.connect(lambda on: self.enabled.setText("UPLOADS ON" if on else "UPLOADS OFF"))
        self.auto = button("SEND EACH QSO WHEN LOGGED", checkable=True)
        self.lookup = button("LOOK UP CALLSIGNS", checkable=True)       # HamQTH only
        self.result = label("", "status")
        self.result.setWordWrap(True)
        toggles = QHBoxLayout()
        toggles.addWidget(self.enabled)
        toggles.addWidget(self.auto, 1)
        toggles.addWidget(self.lookup)
        # LoTW only: what it can be asked for
        self.qsl_btn = button("GET CONFIRMATIONS", on_click=self._get_confirmations)
        self.users_btn = button("GET LoTW USER LIST", on_click=self._get_users)
        asks = QHBoxLayout()
        asks.addWidget(self.qsl_btn)
        asks.addWidget(self.users_btn)
        ctx.logger.confirmationsDone.connect(self._asked)
        ctx.lotwUsersDone.connect(self._asked)
        btns = QHBoxLayout()
        btns.addWidget(button("CLOSE", on_click=self.accept))
        self.test_btn = button("TEST", on_click=self._test)
        btns.addWidget(self.test_btn)
        btns.addWidget(button("SAVE", "primary", on_click=self._save))
        right = QVBoxLayout()
        right.setSpacing(8)
        self.title = label("", "title")
        right.addWidget(self.title)
        right.addWidget(self.help)
        right.addLayout(self.form)
        right.addLayout(toggles)
        right.addLayout(asks)
        right.addWidget(self.result, 1)
        right.addLayout(btns)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(12)
        lay.addWidget(self.list)
        lay.addLayout(right, 1)
        host = parent.window()
        self.resize(min(780, host.width() - 30), min(480, host.height() - 40))
        self._tested.connect(self._show_test)
        self.list.currentRowChanged.connect(self._show)
        self._fill_list()
        self.list.setCurrentRow(0)
        self._show(0)            # the row is already current, so no signal fills the form in

    def _fill_list(self):
        row = max(0, self.list.currentRow())
        cfgs = self.ctx.logger.services()
        self.list.blockSignals(True)
        self.list.clear()
        for k in self.keys:
            self.list.addItem(("ON   " if cfgs[k]["enabled"] else "        ") + logsync.SERVICES[k].name)
        self.list.setCurrentRow(row)
        self.list.blockSignals(False)

    def _show(self, row: int):
        if row < 0:
            return
        key = self.keys[row]
        svc, cfg = logsync.SERVICES[key], self.ctx.logger.services()[key]
        self.title.setText(svc.name.upper())
        self.help.setText(svc.help)
        while self.form.count():
            item = self.form.takeAt(0)
            for i in range(item.layout().count() if item.layout() else 0):
                w = item.layout().itemAt(i).widget()
                if w:
                    w.hide()             # gone from the screen now, not when Qt gets round to deleting it
                    w.deleteLater()
        self.edits = {}
        for i, f in enumerate(svc.fields):
            e = QLineEdit(cfg.get(f.key) or f.default)
            if f.secret:
                e.setEchoMode(QLineEdit.Password)
            self.edits[f.key] = e
            self.form.addLayout(field(f.label + (" (optional)" if f.optional else ""), e), i // 2, i % 2)
        saved = self.ctx.settings.get("log_services") or {}
        stored = saved.get(key) or {}
        # HamQTH is there to look stations up and to keep a copy of the log: until the operator
        # has saved it once, both switches are offered as on (nothing happens before SAVE)
        fresh = key == "hamqth" and key not in saved
        self.enabled.setChecked(True if fresh else bool(stored.get("enabled")))
        self.auto.setChecked(True if fresh else bool(stored.get("auto")))
        self.lookup.setVisible(key == "hamqth")
        self.lookup.setChecked(stored.get("lookup", True) is not False)
        for b in (self.qsl_btn, self.users_btn):
            b.setVisible(key == "lotw")
        self.result.setText(self._lotw_state() if key == "lotw" else "")

    def _lotw_state(self) -> str:
        """Where LoTW stands: when confirmations were last asked for, and how old the user list is."""
        s, users = self.ctx.settings, self.ctx.lotw_users
        asked = float(s.get("lotw_checked") or 0)
        parts = [f"{sum(1 for c in self.ctx.log.confirmations().values() if 'lotw' in c)} contacts confirmed by LoTW"
                 + (time.strftime(", last asked %d %b %H:%MZ", time.gmtime(asked)) if asked else ", never asked yet")]
        if users.last:
            parts.append(f"User list: {len(users.last):,} stations, {users.age_s() / 86400:.0f} days old")
        else:
            parts.append("No LoTW user list yet: GET LoTW USER LIST downloads it (about 5 MB, no login)")
        return ".  ".join(parts) + "."

    def _get_confirmations(self):
        self.result.setText("Asking LoTW...")
        self.ctx.logger.fetch_confirmations(quiet=False)

    def _get_users(self):
        if self.ctx.fetch_lotw_users():
            self.result.setText("Downloading the LoTW user list...")

    def _asked(self, text: str, _ok: bool) -> None:
        try:
            if self.keys[self.list.currentRow()] == "lotw":
                self.result.setText(text)
        except RuntimeError:                         # the window has gone
            pass

    def _values(self) -> tuple[str, dict]:
        key = self.keys[self.list.currentRow()]
        return key, {k: e.text().strip() for k, e in self.edits.items()}

    def _save(self):
        key, values = self._values()
        svc = logsync.SERVICES[key]
        on = self.enabled.isChecked()
        if on and not logsync.configured(svc, values):
            self.result.setText("Fill in every field before switching uploads on.")
            return
        self.ctx.logger.save_service(key, values, on, self.auto.isChecked(),
                                     self.lookup.isChecked() if key == "hamqth" else None)
        self._fill_list()
        self.result.setText("Saved." + ("" if on else " Uploads to this logbook are off."))

    def _test(self):
        key, values = self._values()
        # settings of this service that have no box here (a server address set for testing) apply too
        stored = (self.ctx.settings.get("log_services") or {}).get(key) or {}
        values = {**{k: v for k, v in stored.items() if k not in values and k not in ("enabled", "auto", "lookup")},
                  **values}
        self.test_btn.setEnabled(False)
        self.result.setText("Checking...")
        threading.Thread(target=lambda: self._tested.emit(logsync.test(key, values)),
                         daemon=True).start()

    def _show_test(self, r):
        self.test_btn.setEnabled(True)
        self.result.setText(("OK: " if r.ok else "PROBLEM: ") + r.detail)


class ExportDialog(QDialog):
    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.folder = Path.home() / "Documents" / "Hertzmes"
        last = float(ctx.settings.get("last_export_ts") or 0)
        counts = (ctx.log.count(), len(ctx.log.entries(since=last)) if last else ctx.log.count(),
                  len(ctx.log.entries(since=self._midnight())))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("EXPORT LOG AS ADIF", "title"))
        note = label("An ADIF file can be uploaded on the websites of LoTW (after signing it with "
                     "TQSL), QRZ.com, eQSL.cc, Club Log, HRDLog.net and HamQTH, and imported by "
                     "nearly every logging program. To bring an old log IN from another program, "
                     "tap IMPORT A LOG FILE.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(button(f"ALL ({counts[0]})", on_click=lambda: self._export(0)))
        row.addWidget(button(f"NEW SINCE LAST EXPORT ({counts[1]})", "primary",
                             on_click=lambda: self._export(last)))
        row.addWidget(button(f"TODAY UTC ({counts[2]})", on_click=lambda: self._export(self._midnight())))
        lay.addLayout(row)
        self.result = label("", "status")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.result)
        row2 = QHBoxLayout()
        self.open_btn = button("OPEN FOLDER", on_click=self._open)
        self.open_btn.setEnabled(False)
        row2.addWidget(self.open_btn)
        # the way in to the import window (old logs from other programs)
        self.import_btn = button("IMPORT A LOG FILE", on_click=self._import)
        row2.addWidget(self.import_btn)
        row2.addWidget(button("CLOSE", on_click=self.accept))
        lay.addLayout(row2)
        self.setMinimumWidth(min(700, parent.window().width() - 40))

    def _import(self):
        """Close this window and open the one that brings an old log in from an ADIF file."""
        from .import_ui import ImportDialog

        host = self.parent()
        self.accept()
        ImportDialog(host, self.ctx).exec()

    @staticmethod
    def _midnight() -> float:
        t = time.gmtime()
        return calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0))

    def _export(self, since: float):
        s = self.ctx.settings
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"hertzmes-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.adi"
            n = self.ctx.log.export_adif(path, s.get("callsign") or "", s.get("grid") or "", since)
        except OSError as e:
            self.result.setText(f"Export failed: {e}")
            return
        if n == 0:
            path.unlink(missing_ok=True)
            self.result.setText("No QSOs in that selection; nothing was written.")
            return
        self.ctx.settings.set("last_export_ts", time.time())
        self.result.setText(f"Wrote {n} QSO{'s' if n != 1 else ''} to\n{path}")
        self.open_btn.setEnabled(True)

    def _open(self):
        try:
            os.startfile(str(self.folder))             # Windows Explorer
        except (OSError, AttributeError):
            self.result.setText(f"Folder: {self.folder}")


# ==========================================================================
class RigRow(QWidget):
    """What the RIG page shows, in one row the height of the entry row below it: which radio,
    where it is tuned, band, mode, the signal meter and whether it is transmitting. So the
    operator logging a contact does not have to go back to the RIG page to see."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.radio = label("", "value")
        self.freq = label("", "value")
        self.band = label("", "value")
        self.mode = label("", "value")
        self.state = label("", "value")
        self.meter = SMeter(ctx.colors)
        self.meter.setFixedHeight(44)
        for w in (self.radio, self.freq, self.band, self.mode, self.state):
            w.setFixedHeight(44)                     # the height of the boxes in the entry row
        self.radio.setMinimumWidth(60)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(field("RADIO", self.radio), 3)
        lay.addLayout(field("FREQUENCY MHz", self.freq), 3)
        lay.addLayout(field("BAND", self.band), 1)
        lay.addLayout(field("MODE", self.mode), 1)
        lay.addLayout(field("SIGNAL", self.meter), 4)
        lay.addLayout(field("STATE", self.state), 3)
        ctx.rig.stateChanged.connect(self.show_state)
        ctx.rig.connectionChanged.connect(lambda *_: self.show_state(ctx.rig.state))
        ctx.settingsChanged.connect(lambda key: key == "theme" and self.meter.set_colors(ctx.colors))
        self.show_state(ctx.rig.state)

    def text(self) -> str:
        """The row as one line (for checks)."""
        return "  ".join(w.text() for w in (self.radio, self.freq, self.band, self.mode, self.state))

    def show_state(self, st) -> None:
        rig = self.ctx.rig
        if not rig.connected:
            for w in (self.freq, self.band, self.mode):
                w.setText("")
            self.radio.setText("NO RADIO")
            self.state.setText("CONNECT ON RIG")
            self.meter.set_value(None, False)
            return
        self.radio.setText((rig.preset.name if rig.preset else "")[:16].upper())
        self.freq.setText(f"{st.freq / 1e6:.5f}" if st.freq else "")
        self.band.setText(band_for(st.freq) or "")
        self.mode.setText(st.mode.value if st.mode else "")
        self.meter.set_value(st.smeter, st.ptt)
        if st.ptt:
            self.state.setText("ON AIR")
        elif st.split and st.tx_freq:
            self.state.setText(f"SPLIT TX {st.tx_freq / 1e6:.4f}")
        elif st.split:
            self.state.setText("SPLIT")
        else:
            self.state.setText("RECEIVING")


class LogPage(QWidget):
    COLS = ["UTC", "CALL", "MHz", "MODE", "SENT", "RCVD", "GRID", "NAME / NOTES", "UPLOADED"]

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.call = QLineEdit()
        self.call.setMaxLength(14)
        self.mode = TouchCombo(LOG_MODES)
        self.sent = QLineEdit("59")
        self.rcvd = QLineEdit("59")
        self.grid = QLineEdit()
        self.grid.setMaxLength(8)
        self.notes = QLineEdit()
        for w, width in ((self.sent, 62), (self.rcvd, 62), (self.grid, 84), (self.mode, 100)):
            w.setFixedWidth(width)
        entry = QHBoxLayout()
        entry.setSpacing(6)
        entry.addLayout(field("CALLSIGN", self.call), 2)
        entry.addLayout(field("MODE", self.mode))
        entry.addLayout(field("SENT", self.sent))
        entry.addLayout(field("RCVD", self.rcvd))
        entry.addLayout(field("GRID", self.grid))
        entry.addLayout(field("NOTES", self.notes), 3)
        entry.addWidget(button("LOOK UP", on_click=self._look_up), 0, Qt.AlignBottom)
        entry.addWidget(button("LOG QSO", "primary", on_click=self._add), 0, Qt.AlignBottom)

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.Stretch)
        touch_scroll(self.table)

        self.info = label("", "status")
        self.info.setMinimumWidth(10)        # a long line must not widen the window
        foot = QHBoxLayout()
        foot.setSpacing(6)
        foot.addWidget(self.info, 1)
        # the band plan for a band: where Morse, the digital modes and speech are, for this license
        self.plan = TouchCombo()
        self.plan.addItem("BAND PLAN", "")
        for b in bandplan.BANDS:
            self.plan.addItem(b.name, b.name)
        self.plan.setFixedWidth(128)
        self.plan.activated.connect(self._band_plan)
        foot.addWidget(self.plan)
        foot.addWidget(button("EDIT", on_click=self._edit))
        foot.addWidget(button("DELETE", "danger", on_click=self._delete))
        # one button for both ways (a seventh button would not fit the small screen): the window it
        # opens exports the log, and its IMPORT A LOG FILE opens the import window
        self.files_btn = button("IMPORT\nEXPORT", on_click=lambda: ExportDialog(self, ctx).exec())
        foot.addWidget(self.files_btn)
        foot.addWidget(button("UPLOAD", "primary", on_click=lambda: ctx.logger.upload()))
        foot.addWidget(button("ACCOUNTS", on_click=self._accounts))
        foot.addWidget(button("NICKNAMES", on_click=self._nicknames))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.rig_row = RigRow(ctx)                   # the RIG page's readings, above the entry row
        lay.addWidget(self.rig_row)
        lay.addLayout(entry)
        lay.addWidget(self.table, 1)
        lay.addLayout(foot)

        self.call.returnPressed.connect(self._add)
        ctx.rig.stateChanged.connect(self._rig_state)
        ctx.logger.changed.connect(self._reload)
        ctx.nicknamesChanged.connect(self._reload)
        self._last_rig_mode = None
        self._reload()

    def showEvent(self, e):
        super().showEvent(e)
        # once a day, opening the LOG page asks LoTW for new confirmations (if its login is saved)
        if self.ctx.logger.lotw_ready() and \
                timesync.now() - float(self.ctx.settings.get("lotw_checked") or 0) > 86400:
            self.ctx.logger.fetch_confirmations(quiet=True)

    def _rig_state(self, st):
        mode = st.mode.value if st.mode else None
        if mode != self._last_rig_mode:
            self._last_rig_mode = mode
            m = log_mode_for(mode)
            if m:
                self.mode.select_data(m)
                rst = "599" if m in ("CW", "RTTY") else "59"
                self.sent.setText(rst)
                self.rcvd.setText(rst)

    def _band_plan(self, _index: int) -> None:
        name = self.plan.currentData()
        self.plan.setCurrentIndex(0)                 # the box is a way in, not a setting: it goes back to its caption
        if name:
            BandPlanDialog(self.window(), self.ctx, name).exec()

    def _look_up(self):
        """Who is this? The callbook card for the callsign typed, or for the contact selected below."""
        call = self.ctx.nicknames.resolve(self.call.text().strip()) \
            or (self._selected().call if self._selected() else "")
        if not call:
            self.ctx.error("Enter a callsign or a nickname, or select a contact, to look up.")
            return
        self.ctx.callbook.show(self.window(), call)

    def _nicknames(self):
        NicknamesDialog(self.window(), self.ctx).exec()

    def _add(self):
        """Manual entry: what the operator typed is offered in the same confirmation
        dialog as automatic entries, so everything is checked once before it is stored."""
        freq = self.ctx.rig.state.freq
        if not self.call.text().strip():
            self.ctx.error("Enter a callsign.")
            return
        call = self.ctx.nicknames.resolve(self.call.text().strip())      # a nickname may be typed instead
        self.ctx.logger.propose(Qso(call, freq, self.mode.currentData(), self.sent.text(),
                                    self.rcvd.text(), self.grid.text(), "", self.notes.text()),
                                "CHECK AND SAVE")
        for w in (self.call, self.grid, self.notes):
            w.clear()

    def _reload(self):
        rows = self.ctx.log.entries(limit=300, newest_first=True)
        marks = self.ctx.log.upload_marks(sent_only=True)
        confirmed = self.ctx.log.confirmations()
        enabled = [k for k, c in self.ctx.logger.services().items() if c["enabled"]]
        self.table.setRowCount(len(rows))
        for r, q in enumerate(rows):
            m = marks.get(q.id, {})
            up = " ".join(logsync.SERVICES[k].short + ("" if m[k] else "!") for k in logsync.SERVICES
                          if k in m and not (k == "lotw" and "lotw" in confirmed.get(q.id, {})))
            if "lotw" in confirmed.get(q.id, {}):        # the other station's log agrees: a QSL
                up = (up + " LoTW=QSL").strip()
            vals = [time.strftime("%m-%d %H:%M", time.gmtime(q.ts)), self.ctx.nicknames.named(q.call),
                    f"{q.freq / 1e6:.4f}",
                    q.mode, q.rst_sent, q.rst_rcvd, q.grid,
                    " / ".join(x for x in (q.name, q.notes) if x), up]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v or "")
                item.setData(Qt.UserRole, q.id)
                self.table.setItem(r, c, item)
        pending = self.ctx.logger.pending_counts() if enabled else {}
        waiting = ", ".join(f"{n} for {logsync.SERVICES[k].short}" for k, n in pending.items() if n)
        self.info.setText(f"{self.ctx.log.count()} QSOs" + (f"   waiting to upload: {waiting}" if waiting else ""))

    def _selected(self) -> Qso | None:
        item = self.table.item(self.table.currentRow(), 1)
        return self.ctx.log.get(item.data(Qt.UserRole)) if item else None

    def _edit(self):
        q = self._selected()
        if q is None:
            self.ctx.error("Select a QSO to edit.")
        else:
            self.ctx.logger.propose(q, f"EDIT QSO WITH {q.call}")

    def _delete(self):
        q = self._selected()
        if q and confirm(self, f"Delete QSO with {q.call}? It is not removed from online "
                               "logbooks it was already sent to.", "DELETE"):
            self.ctx.log.delete(q.id)
            self.ctx.logger.changed.emit()

    def _accounts(self):
        AccountsDialog(self, self.ctx).exec()
        self._reload()
