"""SQLite QSO log with ADIF export and per-service upload tracking."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, config, timesync
from .geo import band_for

LOG_MODES = ["SSB", "CW", "FM", "AM", "RTTY", "FT8", "FT4", "JS8", "PSK31", "OLIVIA", "PKT"]
_RIG_TO_LOG = {"USB": "SSB", "LSB": "SSB", "CW": "CW", "CW-R": "CW", "AM": "AM", "FM": "FM",
               "RTTY": "RTTY", "RTTY-R": "RTTY"}
# log mode -> (ADIF MODE, SUBMODE)
_ADIF = {"FT4": ("MFSK", "FT4"), "JS8": ("MFSK", "JS8"), "PSK31": ("PSK", "PSK31")}
_FIELDS = ("ts", "call", "freq", "mode", "rst_sent", "rst_rcvd", "grid", "name", "notes")
# Further details of the other station, usually from a callbook lookup, kept under their
# lower-case ADIF names. key -> ADIF tag, in the order they are exported.
EXTRA = {"qth": "QTH", "country": "COUNTRY", "state": "STATE", "cnty": "CNTY", "dxcc": "DXCC", "cqz": "CQZ",
         "ituz": "ITUZ", "cont": "CONT", "iota": "IOTA", "qsl_via": "QSL_VIA",
         # a contact made in a contest, or to or from a park or a summit (the CONTEST page fills these in)
         "contest_id": "CONTEST_ID", "stx": "STX", "srx": "SRX", "stx_string": "STX_STRING",
         "srx_string": "SRX_STRING", "class": "CLASS", "arrl_sect": "ARRL_SECT",
         "sig": "SIG", "sig_info": "SIG_INFO", "pota_ref": "POTA_REF", "sota_ref": "SOTA_REF",
         "my_sig": "MY_SIG", "my_sig_info": "MY_SIG_INFO", "my_pota_ref": "MY_POTA_REF",
         "my_sota_ref": "MY_SOTA_REF"}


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
    extra: dict = field(default_factory=dict)    # qth, country, state, zones...: see EXTRA

    def cleaned(self) -> "Qso":
        extra = {k: str(v).strip() for k, v in (self.extra or {}).items() if k in EXTRA and str(v).strip()}
        return Qso(self.call.strip().upper(), int(self.freq), self.mode.strip().upper(),
                   self.rst_sent.strip(), self.rst_rcvd.strip(), self.grid.strip().upper(),
                   self.name.strip(), self.notes.strip(), int(self.ts or timesync.now()), self.id, extra)


def _extra(text) -> dict:
    """The stored JSON of a contact's further details (anything unreadable counts as none)."""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return {k: str(v) for k, v in data.items() if k in EXTRA and v} if isinstance(data, dict) else {}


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
            + f("NAME", q.name) + "".join(f(tag, (q.extra or {}).get(key, "")) for key, tag in EXTRA.items())
            + f("COMMENT", q.notes) + f("STATION_CALLSIGN", my_call.upper())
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
        if "extra" not in have:                      # callbook details, as JSON
            self.db.execute("ALTER TABLE qso ADD COLUMN extra TEXT DEFAULT ''")
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS upload(
                 qso_id INTEGER NOT NULL, service TEXT NOT NULL, ok INTEGER NOT NULL,
                 detail TEXT, ts INTEGER NOT NULL, PRIMARY KEY(qso_id, service))""")
        # contacts the other station has confirmed, and where (so far only "lotw")
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS confirm(
                 qso_id INTEGER NOT NULL, service TEXT NOT NULL, date TEXT NOT NULL,
                 PRIMARY KEY(qso_id, service))""")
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
        cols = _FIELDS + ("extra",)
        values = tuple(getattr(q, k) for k in _FIELDS) + (json.dumps(q.extra, sort_keys=True) if q.extra else "",)
        if q.id is None:
            cur = self.db.execute(
                f"INSERT INTO qso({','.join(cols)}) VALUES({','.join('?' * len(cols))})", values)
            q.id = cur.lastrowid
        else:
            self.db.execute(f"UPDATE qso SET {','.join(k + '=?' for k in cols)} WHERE id=?",
                            values + (q.id,))
            self.db.execute("DELETE FROM upload WHERE qso_id=?", (q.id,))
        self.db.commit()
        return q.id

    def _rows(self, where: str = "", args=(), order: str = "ts, id") -> list[Qso]:
        rows = self.db.execute(
            f"SELECT id,{','.join(_FIELDS)},extra FROM qso {where} ORDER BY {order}", args).fetchall()
        return [Qso(id=r[0], ts=r[1], call=r[2], freq=r[3], mode=r[4], rst_sent=r[5] or "",
                    rst_rcvd=r[6] or "", grid=r[7] or "", name=r[8] or "", notes=r[9] or "",
                    extra=_extra(r[10]))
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
        self.db.execute("DELETE FROM confirm WHERE qso_id=?", (qso_id,))
        self.db.commit()

    # ---- confirmations ---------------------------------------------------------------
    def set_confirmed(self, qso_id: int, service: str, date: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO confirm(qso_id, service, date) VALUES(?,?,?)",
                        (qso_id, service, date))
        self.db.commit()

    def confirmations(self) -> dict[int, dict[str, str]]:
        """qso id -> {service: date confirmed}"""
        out: dict[int, dict[str, str]] = {}
        for qso_id, service, date in self.db.execute("SELECT qso_id, service, date FROM confirm"):
            out.setdefault(qso_id, {})[service] = date
        return out

    def set_details(self, qso_id: int, grid: str, extra: dict) -> None:
        """Add to what is known about the other station of a contact (from a confirmation).
        Unlike save(), this is not a correction by the operator: nothing is uploaded again."""
        clean = {k: str(v).strip() for k, v in (extra or {}).items() if k in EXTRA and str(v).strip()}
        self.db.execute("UPDATE qso SET grid=?, extra=? WHERE id=?",
                        (grid.strip().upper(), json.dumps(clean, sort_keys=True) if clean else "", qso_id))
        self.db.commit()

    def add_many(self, qsos, dealt_with=(), confirmed=None, updates=(), detail: str = "imported") -> list[int]:
        """An import: many contacts stored in ONE transaction (all of it or nothing), with one
        insertion instead of save()'s write to disk per contact. Returns the new ids, in order.
          qsos        new contacts (an id they carry is ignored)
          dealt_with  the online logbooks (service keys) each NEW contact counts as already sent
                      to, so that an old log brought in is not uploaded by surprise; `detail` is
                      what their upload marks say
          confirmed   {position in qsos: {service: date}}: confirmations that came with them
          updates     for contacts already in the log: (id, grid, name, extra, {service: date}).
                      Like set_details() this adds to what is known; no upload mark is touched."""
        new = [q.cleaned() for q in qsos]
        for q in new:
            if not q.call:
                raise ValueError("callsign required")
            if q.freq <= 0:
                raise ValueError("frequency required")
        cols = ("id",) + _FIELDS + ("extra",)
        now = int(time.time())
        with self.db:                    # commits at the end, or undoes everything if anything fails
            first = self.db.execute("SELECT COALESCE(MAX(id), 0) FROM qso").fetchone()[0] + 1
            ids = list(range(first, first + len(new)))
            self.db.executemany(
                f"INSERT INTO qso({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                ((i,) + tuple(getattr(q, k) for k in _FIELDS)
                 + (json.dumps(q.extra, sort_keys=True) if q.extra else "",) for i, q in zip(ids, new)))
            self.db.executemany("INSERT OR REPLACE INTO upload(qso_id,service,ok,detail,ts) VALUES(?,?,1,?,?)",
                                ((i, service, detail[:300], now) for service in dealt_with for i in ids))
            marks = [(ids[n], service, date) for n, found in (confirmed or {}).items()
                     for service, date in found.items()]
            for qso_id, grid, name, extra, found in updates:
                clean = {k: str(v).strip() for k, v in (extra or {}).items() if k in EXTRA and str(v).strip()}
                self.db.execute("UPDATE qso SET grid=?, name=?, extra=? WHERE id=?",
                                (grid.strip().upper(), name.strip(),
                                 json.dumps(clean, sort_keys=True) if clean else "", qso_id))
                marks += [(qso_id, service, date) for service, date in (found or {}).items()]
            self.db.executemany("INSERT OR REPLACE INTO confirm(qso_id, service, date) VALUES(?,?,?)", marks)
        return ids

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

    def upload_marks(self, sent_only: bool = False) -> dict[int, dict[str, bool]]:
        """qso id -> {service: accepted}. sent_only: without the marks an import put on contacts so that
        they are not uploaded (those were never sent from here, and the LOG page must not say they were)."""
        out: dict[int, dict[str, bool]] = {}
        from .adif_import import IMPORTED    # an imported contact was never sent from here: no mark

        for qso_id, service, ok in self.db.execute("SELECT qso_id, service, ok FROM upload WHERE detail IS NOT ?",
                                                   (IMPORTED if sent_only else "(none)",)):
            out.setdefault(qso_id, {})[service] = bool(ok)
        return out
