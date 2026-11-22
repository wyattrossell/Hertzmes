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

from .. import logsync, timesync
from ..logbook import LOG_MODES, Qso, log_mode_for
from .widgets import TouchCombo, button, confirm, field, label, touch_scroll


# ==========================================================================
class QsoDialog(QDialog):
    """Review, correct and save one contact."""

    saved = Signal(object)                 # Qso

    def __init__(self, parent, qso: Qso, title: str, save_text: str = "SAVE TO LOG"):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.qso = qso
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
        self.problem = label("", "note")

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
        g.addLayout(field("NOTES", self.notes), 2, 0, 1, 4)
        row = QHBoxLayout()
        row.addWidget(button("DISCARD", on_click=self.reject))
        row.addWidget(button(save_text, "primary", on_click=self._save))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label(title, "title"))
        lay.addLayout(g)
        lay.addWidget(self.problem)
        lay.addLayout(row)
        host = parent.window() if parent else None
        self.setMinimumWidth(min(720, host.width() - 40) if host else 640)
        for w in (self.call, self.when, self.mhz, self.sent, self.rcvd, self.grid, self.name,
                  self.notes):
            w.returnPressed.connect(self._save)

    def result_qso(self) -> Qso | None:
        """The edited contact, or None (with self.problem set) if something is invalid."""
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
        return Qso(call, freq, self.mode.currentData(), self.sent.text(), self.rcvd.text(),
                   self.grid.text(), self.name.text(), self.notes.text(), ts, self.qso.id)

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
    _uploaded = Signal(object)               # [(service key, qso id, Result | None)] from worker

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.parent_widget: QWidget | None = None
        self._queue: list[tuple[Qso, str]] = []
        self._dlg: QsoDialog | None = None
        self._busy = False
        self._again = False
        self._uploaded.connect(self._store_results)

    # ---- confirm and save -------------------------------------------------------
    def propose(self, qso: Qso, title: str = "CONTACT COMPLETE: CHECK AND SAVE") -> None:
        """Offer a contact for logging. Nothing is stored until the operator saves."""
        self._queue.append((qso, title))
        self._next()

    def _next(self) -> None:
        if self._dlg is not None or not self._queue:
            return
        qso, title = self._queue.pop(0)
        dlg = QsoDialog(self.parent_widget, qso, title, "SAVE CHANGES" if qso.id else "SAVE TO LOG")
        self._dlg = dlg
        dlg.saved.connect(self._save)
        dlg.finished.connect(self._closed)
        dlg.open()                               # does not block: the radio keeps running

    def _closed(self, _result) -> None:
        self._dlg = None
        self._next()

    def _save(self, qso: Qso) -> None:
        new = qso.id is None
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

    def save_service(self, key: str, values: dict, enabled: bool, auto: bool) -> None:
        svc = logsync.SERVICES[key]
        stored = dict(self.ctx.settings.get("log_services") or {})
        plain = {"enabled": enabled, "auto": auto}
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
        self.result = label("", "status")
        self.result.setWordWrap(True)
        toggles = QHBoxLayout()
        toggles.addWidget(self.enabled)
        toggles.addWidget(self.auto, 1)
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
                    w.deleteLater()
        self.edits = {}
        for i, f in enumerate(svc.fields):
            e = QLineEdit(cfg.get(f.key) or f.default)
            if f.secret:
                e.setEchoMode(QLineEdit.Password)
            self.edits[f.key] = e
            self.form.addLayout(field(f.label + (" (optional)" if f.optional else ""), e), i // 2, i % 2)
        stored = (self.ctx.settings.get("log_services") or {}).get(key) or {}
        self.enabled.setChecked(bool(stored.get("enabled")))
        self.auto.setChecked(bool(stored.get("auto")))
        self.result.setText("")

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
        self.ctx.logger.save_service(key, values, on, self.auto.isChecked())
        self._fill_list()
        self.result.setText("Saved." + ("" if on else " Uploads to this logbook are off."))

    def _test(self):
        key, values = self._values()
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
                     "nearly every logging program.", "note")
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
        row2.addWidget(button("CLOSE", on_click=self.accept))
        lay.addLayout(row2)
        self.setMinimumWidth(min(700, parent.window().width() - 40))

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
        foot = QHBoxLayout()
        foot.setSpacing(6)
        foot.addWidget(self.info, 1)
        foot.addWidget(button("EDIT", on_click=self._edit))
        foot.addWidget(button("DELETE", "danger", on_click=self._delete))
        foot.addWidget(button("EXPORT", on_click=lambda: ExportDialog(self, ctx).exec()))
        foot.addWidget(button("UPLOAD", "primary", on_click=lambda: ctx.logger.upload()))
        foot.addWidget(button("ACCOUNTS", on_click=self._accounts))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(entry)
        lay.addWidget(self.table, 1)
        lay.addLayout(foot)

        self.call.returnPressed.connect(self._add)
        ctx.rig.stateChanged.connect(self._rig_state)
        ctx.logger.changed.connect(self._reload)
        self._last_rig_mode = None
        self._reload()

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

    def _add(self):
        """Manual entry: what the operator typed is offered in the same confirmation
        dialog as automatic entries, so everything is checked once before it is stored."""
        freq = self.ctx.rig.state.freq
        if not self.call.text().strip():
            self.ctx.error("Enter a callsign.")
            return
        self.ctx.logger.propose(Qso(self.call.text(), freq, self.mode.currentData(), self.sent.text(),
                                    self.rcvd.text(), self.grid.text(), "", self.notes.text()),
                                "CHECK AND SAVE")
        for w in (self.call, self.grid, self.notes):
            w.clear()

    def _reload(self):
        rows = self.ctx.log.entries(limit=300, newest_first=True)
        marks = self.ctx.log.upload_marks()
        enabled = [k for k, c in self.ctx.logger.services().items() if c["enabled"]]
        self.table.setRowCount(len(rows))
        for r, q in enumerate(rows):
            m = marks.get(q.id, {})
            up = " ".join(logsync.SERVICES[k].short + ("" if m[k] else "!") for k in logsync.SERVICES
                          if k in m)
            vals = [time.strftime("%m-%d %H:%M", time.gmtime(q.ts)), q.call, f"{q.freq / 1e6:.4f}",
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
