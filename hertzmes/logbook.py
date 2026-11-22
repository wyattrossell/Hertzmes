"""SQLite QSO log with ADIF export and per-service upload tracking."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__, config, timesync
from .geo import band_for

LOG_MODES = ["SSB", "CW", "FM", "AM", "RTTY", "FT8", "FT4", "JS8", "PSK31", "OLIVIA", "PKT"]
_RIG_TO_LOG = {"USB": "SSB", "LSB": "SSB", "CW": "CW", "CW-R": "CW", "AM": "AM", "FM": "FM",
               "RTTY": "RTTY", "RTTY-R": "RTTY"}
# log mode -> (ADIF MODE, SUBMODE)
_ADIF = {"FT4": ("MFSK", "FT4"), "JS8": ("MFSK", "JS8"), "PSK31": ("PSK", "PSK31")}
_FIELDS = ("ts", "call", "freq", "mode", "rst_sent", "rst_rcvd", "grid", "name", "notes")


def log_mode_for(rig_mode: str | None) -> str | None:
    """Log mode implied by the radio's mode; None for DATA modes (operator picks)."""
    return _RIG_TO_LOG.get(rig_mode or "")


@dataclass
class Qso:
    call: str = ""
    freq: int = 0                # Hz
    mode: str = "SSB"
    rst_sent: str = ""
    rst_rcvd: str = ""
    grid: str = ""
    name: str = ""
    notes: str = ""
    ts: int = 0                  # UTC seconds; 0 = now
    id: int | None = None

    def cleaned(self) -> "Qso":
        return Qso(self.call.strip().upper(), int(self.freq), self.mode.strip().upper(),
                   self.rst_sent.strip(), self.rst_rcvd.strip(), self.grid.strip().upper(),
                   self.name.strip(), self.notes.strip(), int(self.ts or timesync.now()), self.id)


def adif_field(tag: str, value) -> str:
    value = str(value)
    return f"<{tag}:{len(value.encode('utf-8'))}>{value} " if value else ""


def adif_record(q: Qso, my_call: str = "", my_grid: str = "", extra: str = "") -> str:
    """One QSO as an ADIF record ending in <EOR>."""
    t = time.gmtime(q.ts)
    mode, sub = _ADIF.get(q.mode, (q.mode, ""))
    f = adif_field
    return (f("CALL", q.call) + f("QSO_DATE", time.strftime("%Y%m%d", t))
            + f("TIME_ON", time.strftime("%H%M%S", t)) + f("BAND", band_for(q.freq).upper())
            + f("FREQ", f"{q.freq / 1e6:.6f}") + f("MODE", mode) + f("SUBMODE", sub)
            + f("RST_SENT", q.rst_sent) + f("RST_RCVD", q.rst_rcvd) + f("GRIDSQUARE", q.grid)
            + f("NAME", q.name) + f("COMMENT", q.notes) + f("STATION_CALLSIGN", my_call.upper())
            + f("MY_GRIDSQUARE", my_grid.upper()) + extra + "<EOR>")


def adif_header() -> str:
    return ("Hertzmes log export\n<ADIF_VER:5>3.1.4 <PROGRAMID:8>Hertzmes"
            + adif_field("PROGRAMVERSION", __version__) + "<EOH>\n")


class Logbook:
    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "log.db"
        self.db = sqlite3.connect(str(self.path))
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS qso(
                 id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, call TEXT NOT NULL,
                 freq INTEGER NOT NULL, mode TEXT NOT NULL, rst_sent TEXT, rst_rcvd TEXT,
                 grid TEXT, notes TEXT)""")
        have = {row[1] for row in self.db.execute("PRAGMA table_info(qso)")}
        if "name" not in have:                       # logs written by earlier versions
            self.db.execute("ALTER TABLE qso ADD COLUMN name TEXT DEFAULT ''")
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS upload(
                 qso_id INTEGER NOT NULL, service TEXT NOT NULL, ok INTEGER NOT NULL,
                 detail TEXT, ts INTEGER NOT NULL, PRIMARY KEY(qso_id, service))""")
        self.db.commit()

    # ---- entries ---------------------------------------------------------------
    def add(self, call: str, freq: int, mode: str, rst_sent="", rst_rcvd="", grid="",
            notes="", ts: float | None = None, name: str = "") -> int:
        return self.save(Qso(call, freq, mode, rst_sent, rst_rcvd, grid, name, notes, int(ts or 0)))

    def save(self, q: Qso) -> int:
        """Insert a new QSO, or update the one with q.id. Returns its id. An edited
        QSO loses its upload marks so the corrected version is sent again."""
        q = q.cleaned()
        if not q.call:
            raise ValueError("callsign required")
        if q.freq <= 0:
            raise ValueError("frequency required")
        values = tuple(getattr(q, k) for k in _FIELDS)
        if q.id is None:
            cur = self.db.execute(
                f"INSERT INTO qso({','.join(_FIELDS)}) VALUES({','.join('?' * len(_FIELDS))})", values)
            q.id = cur.lastrowid
        else:
            self.db.execute(f"UPDATE qso SET {','.join(k + '=?' for k in _FIELDS)} WHERE id=?",
                            values + (q.id,))
            self.db.execute("DELETE FROM upload WHERE qso_id=?", (q.id,))
        self.db.commit()
        return q.id

    def _rows(self, where: str = "", args=(), order: str = "ts, id") -> list[Qso]:
        rows = self.db.execute(
            f"SELECT id,{','.join(_FIELDS)} FROM qso {where} ORDER BY {order}", args).fetchall()
        return [Qso(id=r[0], ts=r[1], call=r[2], freq=r[3], mode=r[4], rst_sent=r[5] or "",
                    rst_rcvd=r[6] or "", grid=r[7] or "", name=r[8] or "", notes=r[9] or "")
                for r in rows]

    def get(self, qso_id: int) -> Qso | None:
        rows = self._rows("WHERE id=?", (qso_id,))
        return rows[0] if rows else None

    def entries(self, since: float = 0, limit: int | None = None, newest_first: bool = False):
        order = "ts DESC, id DESC" if newest_first else "ts, id"
        if limit:
            order += f" LIMIT {int(limit)}"
        return self._rows("WHERE ts>=?", (int(since),), order)

    def recent(self, limit: int = 300) -> list[tuple]:
        """Newest first, as tuples (id, ts, call, freq, mode, sent, rcvd, grid, notes, name)."""
        return [(q.id, q.ts, q.call, q.freq, q.mode, q.rst_sent, q.rst_rcvd, q.grid, q.notes, q.name)
                for q in self.entries(limit=limit, newest_first=True)]

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM qso").fetchone()[0]

    def delete(self, qso_id: int) -> None:
        self.db.execute("DELETE FROM qso WHERE id=?", (qso_id,))
        self.db.execute("DELETE FROM upload WHERE qso_id=?", (qso_id,))
        self.db.commit()

    # ---- export ------------------------------------------------------------------
    def export_adif(self, path: Path, my_call: str = "", my_grid: str = "",
                    since: float = 0) -> int:
        rows = self.entries(since)
        with open(path, "w", encoding="utf-8", newline="\n") as out:
            out.write(adif_header())
            for q in rows:
                out.write(adif_record(q, my_call, my_grid) + "\n")
        return len(rows)

    # ---- online logbooks -----------------------------------------------------------
    def set_upload(self, qso_id: int, service: str, ok: bool, detail: str = "") -> None:
        self.db.execute("INSERT OR REPLACE INTO upload(qso_id,service,ok,detail,ts) VALUES(?,?,?,?,?)",
                        (qso_id, service, int(ok), detail[:300], int(time.time())))
        self.db.commit()

    def pending(self, service: str) -> list[Qso]:
        """QSOs not yet accepted by a service, oldest first."""
        return self._rows("WHERE id NOT IN (SELECT qso_id FROM upload WHERE service=? AND ok=1)",
                          (service,))

    def upload_marks(self) -> dict[int, dict[str, bool]]:
        """qso id -> {service: accepted}"""
        out: dict[int, dict[str, bool]] = {}
        for qso_id, service, ok in self.db.execute("SELECT qso_id, service, ok FROM upload"):
            out.setdefault(qso_id, {})[service] = bool(ok)
        return out
