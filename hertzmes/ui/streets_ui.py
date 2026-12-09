"""STREETS: the window (from the MAP page) that fetches the streets of whole counties for the
offline map, shows what is held and deletes it. See hertzmes/streets.py.

Nothing is fetched until the operator has tapped a button here AND said yes to a notice that
tells how many counties, about how many megabytes, and what the other end learns. The work is
done on a thread of its own; CANCEL stops it after the county in hand."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QProgressBar, QVBoxLayout

from .. import streets, timesync
from .widgets import TouchCombo, button, confirm, label, touch_scroll

RADII = (25, 50, 100)               # GET THE COUNTIES ROUND ME: kilometres


def place_text(lat: float, lon: float) -> str:
    return f"{abs(lat):.2f}{'N' if lat >= 0 else 'S'} {abs(lon):.2f}{'E' if lon >= 0 else 'W'}"


class StreetsDialog(QDialog):
    progress = Signal(int, int, str)             # from the fetching thread: done, of how many, the county in hand
    finished = Signal(object)                    # its result (streets.Store.get_many), or the exception

    def __init__(self, parent, ctx, place=None):
        """`place` is (lat, lon, where that came from) of the operator, as the MAP page has it,
        or None when it is not known."""
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.place = ctx, place
        self.store = streets.store()
        self.changed = False
        self._busy = False
        self._stop = threading.Event()
        self._close_after = False
        self._rows: list = []                    # ("state", "KY") or ("county", fips) for each row of the list
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("STREETS FOR THE MAP", "title"))
        note = label("The map that comes with the program stops at highways. The streets inside towns, with their "
                     "names, are fetched a county at a time from the US Census Bureau and kept on this computer: "
                     "after that they need no internet. United States only.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)

        # what to fetch
        self.near_btns = []
        near = QHBoxLayout()
        near.setSpacing(6)
        for km in RADII:
            b = button(f"{km} KM", on_click=lambda _=False, k=km: self.get_near(k))
            self.near_btns.append(b)
            near.addWidget(b)
        self.where = label("", "status")
        self.where.setWordWrap(True)
        self.state = TouchCombo()
        for code, name in streets.states():
            self.state.addItem(name, code)
        self.state_btn = button("GET THIS STATE", on_click=self.get_state)
        whole = QHBoxLayout()
        whole.setSpacing(6)
        whole.addWidget(self.state, 1)
        whole.addWidget(self.state_btn)
        left = QVBoxLayout()
        left.setSpacing(4)
        left.addWidget(label("GET THE COUNTIES ROUND ME, WITHIN", "caption"))
        left.addLayout(near)
        left.addWidget(self.where)
        left.addSpacing(6)
        left.addWidget(label("OR A WHOLE STATE", "caption"))
        left.addLayout(whole)
        left.addStretch(1)

        # what is held
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.setMinimumHeight(120)
        self.list.currentRowChanged.connect(self._row)
        self.del_btn = button("DELETE", "danger", on_click=self.delete)
        right = QVBoxLayout()
        right.setSpacing(4)
        self.held_cap = label("HELD ON THIS COMPUTER", "caption")
        right.addWidget(self.held_cap)
        right.addWidget(self.list, 1)
        right.addWidget(self.del_btn)

        both = QHBoxLayout()
        both.setSpacing(14)
        both.addLayout(left, 1)
        both.addLayout(right, 1)
        lay.addLayout(both, 1)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(10)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(34)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.cancel_btn = button("CANCEL", "danger", on_click=self.cancel)
        self.close_btn = button("CLOSE", "primary", on_click=self.reject)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.close_btn)
        lay.addLayout(row)

        win = parent.window() if parent else None
        self.setMinimumWidth(min(720, win.width() - 40) if win else 720)
        if win is not None:
            self.setMaximumSize(win.width(), win.height())
        self.progress.connect(self._progress)
        self.finished.connect(self._finished)

        if place is not None:
            self.where.setText(f"Round {place_text(place[0], place[1])}, from {place[2]}.")
            home = streets.counties_near(place[0], place[1], 0.0)
            if home:
                self.state.select_data(home[0].state)
        else:
            self.where.setText("Where you are is not known: set your grid locator in SETUP > STATION, or fetch a "
                               "whole state.")
        self._fill()
        self._say_idle()
        self._enable()

    # ---- what is held ----------------------------------------------------------------------------------
    def _fill(self) -> None:
        keep = self._rows[self.list.currentRow()] if 0 <= self.list.currentRow() < len(self._rows) else None
        held = self.store.held()
        self._rows = []
        self.list.blockSignals(True)
        self.list.clear()
        for state, n, size in self.store.by_state():
            self._rows.append(("state", state))
            self.list.addItem(f"{streets.state_name(state)}: {n} {'county' if n == 1 else 'counties'}, "
                              f"{streets.megabytes(size)}")
            for e in held:
                if e["state"] == state:
                    self._rows.append(("county", e["fips"]))
                    self.list.addItem(f"      {e['name']}, {streets.megabytes(e.get('bytes', 0))}")
        if not self._rows:
            self.list.addItem("No streets yet.")
        self.list.blockSignals(False)
        self.list.setCurrentRow(self._rows.index(keep) if keep in self._rows else -1)
        total = self.store.size()
        self.held_cap.setText("HELD ON THIS COMPUTER" + (f": {streets.megabytes(total)}" if self._rows else ""))
        self._enable()

    def _row(self, _row: int) -> None:
        self._enable()

    def chosen(self):
        row = self.list.currentRow()
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def _enable(self) -> None:
        idle = not self._busy
        for b in self.near_btns:
            b.setEnabled(idle and self.place is not None)
        self.state_btn.setEnabled(idle)
        self.state.setEnabled(idle)
        pick = self.chosen()
        self.del_btn.setEnabled(idle and pick is not None)
        self.del_btn.setText("DELETE" if pick is None else "DELETE THE STATE" if pick[0] == "state" else "DELETE THE COUNTY")
        self.cancel_btn.setVisible(self._busy)
        self.close_btn.setEnabled(True)

    def _say_idle(self) -> None:
        if self.store.index:
            self.status.setText("Zoom in on the map (+) past its old closest view to see the streets and their names. "
                                + streets.CREDIT + ".")
        else:
            self.status.setText("Nothing is fetched until you choose above and say yes. " + streets.CREDIT + ".")

    def delete(self) -> None:
        pick = self.chosen()
        if pick is None or self._busy:
            return
        if pick[0] == "state":
            n = sum(1 for e in self.store.held() if e["state"] == pick[1])
            what = f"the streets of all {n} counties held of {streets.state_name(pick[1])}" if n != 1 else \
                f"the streets of the one county held of {streets.state_name(pick[1])}"
        else:
            e = next(e for e in self.store.held() if e["fips"] == pick[1])
            what = f"the streets of {e['name']}, {e['state']}"
        if not confirm(self, f"Delete {what} from this computer? They can be fetched again later.", "DELETE",
                       title="DELETE STREETS"):
            return
        if pick[0] == "state":
            self.store.delete_state(pick[1])
        else:
            self.store.delete(pick[1])
        self.changed = True
        self._fill()
        self.status.setText(f"Deleted {what}.")

    # ---- fetching ----------------------------------------------------------------------------------------
    def get_near(self, km: int) -> None:
        if self.place is None or self._busy:
            return
        found = streets.counties_near(self.place[0], self.place[1], km)
        if not found:
            self.status.setText(f"No US county lies within {km} km of {place_text(self.place[0], self.place[1])}: "
                                "there are street files for the United States only.")
            return
        self._ask(found, f"within {km} km of you", near=True)

    def get_state(self) -> None:
        if self._busy:
            return
        code = self.state.currentData()
        self._ask(streets.counties_of(code), f"of {streets.state_name(code)}", near=False)

    def _ask(self, found: list, words: str, near: bool) -> None:
        todo = [c for c in found if not self.store.has(c.fips)]
        have = len(found) - len(todo)
        if not todo:
            self.status.setText(f"All {len(found)} counties {words} are held already." if len(found) != 1 else
                                f"The one county {words} is held already.")
            return
        fetch_bytes, disk_bytes = streets.estimate(todo)
        n = len(todo)
        text = (f"Fetch the streets of {n} {'county' if n == 1 else 'counties'} {words}"
                + (f" ({have} more {'is' if have == 1 else 'are'} held already)" if have else "") + "?\n\n"
                f"About {streets.megabytes(fetch_bytes)} to fetch over the internet, about "
                f"{streets.megabytes(disk_bytes)} kept on this computer.\n\n"
                "These are public files of the US Census Bureau. Nothing about you or this station is sent, but "
                "its server does see which counties are asked for"
                + (", and those are the ones round you." if near else "."))
        if not confirm(self, text, "FETCH", danger=False, title="FETCH STREETS", width=460):
            return
        self._busy = True
        self._stop.clear()
        self.bar.setRange(0, n)
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText(f"Fetching {n} {'county' if n == 1 else 'counties'}...")
        self._enable()
        stamp = time.strftime("%Y-%m-%d", time.gmtime(timesync.now()))
        store, fips = self.store, [c.fips for c in todo]

        def work():
            try:
                self.finished.emit(store.get_many(fips, self.progress.emit, self._stop.is_set, stamp=stamp))
            except Exception as e:                   # anything at all: the window must come back to life
                self.finished.emit(e)

        threading.Thread(target=work, name="streets", daemon=True).start()

    def _progress(self, done: int, total: int, name: str) -> None:
        self.bar.setValue(done)
        if name and not self._stop.is_set():
            self.status.setText(f"Fetching {done + 1} of {total}: {name}...")
        if done:
            self.changed = True
            self._fill()

    def cancel(self) -> None:
        if self._busy:
            self._stop.set()
            self.status.setText("Stopping once the county in hand is done...")

    def _finished(self, result) -> None:
        self._busy = False
        self.bar.hide()
        self.changed = True
        self._fill()
        if isinstance(result, Exception):
            self.status.setText(f"That did not work: {result}")
        else:
            got, failed = result["got"], result["failed"]
            said = f"Fetched {got} {'county' if got == 1 else 'counties'}." if got else "Nothing was fetched."
            if result["offline"]:
                said = (f"{failed[-1][1]} "
                        + (f"{got} {'county was' if got == 1 else 'counties were'} fetched before that and kept."
                           if got else "Nothing was changed."))
            elif result["cancelled"]:
                said = f"Stopped. {got} {'county was' if got == 1 else 'counties were'} fetched and kept."
            elif failed:
                said += f" {len(failed)} could not be: {failed[0][0]} ({failed[0][1]})" \
                    + (f" and {len(failed) - 1} more." if len(failed) > 1 else ".")
            if got and not result["offline"] and not result["cancelled"] and not failed:
                said += " Zoom in on the map (+) past its old closest view to see the streets and their names."
            self.status.setText(said)
        self._enable()
        if self._close_after:
            super().reject()

    # ---- closing ---------------------------------------------------------------------------------------------
    def reject(self) -> None:
        """CLOSE or Esc. While counties are being fetched that means: stop, then close."""
        if self._busy:
            self._close_after = True
            self.cancel()
            return
        super().reject()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not self._busy:
            self.reject()                            # Enter closes, like the button that is lit
            return
        super().keyPressEvent(e)


def open_streets(parent, ctx, place=None) -> bool:
    """Show the STREETS window. True when what is held was changed."""
    dlg = StreetsDialog(parent, ctx, place)
    dlg.exec()
    return dlg.changed
