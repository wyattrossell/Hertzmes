"""Paths and persistent settings."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "Hertzmes"
OLD_NAME = "FieldDeck"       # what the program was called before; its data folder is carried over


def data_dir() -> Path:
    """Per-user data directory. Override with HERTZMES_HOME (used by tests)."""
    base = os.environ.get("HERTZMES_HOME")
    if not base:
        home = os.environ.get("APPDATA") or str(Path.home())
        base = os.path.join(home, APP_NAME)
        adopt_old_data(Path(home) / OLD_NAME, Path(base))
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return p


def adopt_old_data(old: Path, new: Path) -> bool:
    """First start under the new name: copy the old data folder (log, presets, keys) across.
    The old folder is left as it is, and nothing is done once the new one exists."""
    if new.exists() or not old.is_dir():
        return False
    import shutil

    try:
        shutil.copytree(old, new)
    except OSError:
        shutil.rmtree(new, ignore_errors=True)       # half a copy is worse than none: start clean
        return False
    return True


def load_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        # A corrupt file must not stop the station from starting; keep it for inspection.
        try:
            path.replace(path.with_suffix(path.suffix + ".corrupt"))
        except OSError:
            pass
        return default


def save_json(path: Path, obj: Any) -> None:
    """Atomic write so a power loss in the field never leaves a half-written file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
    os.replace(tmp, path)


DEFAULTS: dict[str, Any] = {
    "callsign": "",
    "grid": "",
    "theme": "tactical",
    "edge_margin": 16,       # px of dead border kept free of touch targets
    "fullscreen": False,
    "tx_timeout_s": 180,     # PTT watchdog
    "secure_enabled": False,  # secured messaging (SECURE page); off until the operator accepts the notice
    "last_preset": "",
    "ptt_latch": False,
    "osk": False,            # built-in on-screen keyboard
    "tx_level": 50,          # digital transmit audio level, percent
    "digi_freq": 1000,       # audio frequency for keyboard modes, Hz
    "slot_freq": 1500,       # lowest transmit tone for FT8/FT4, Hz
    "digi_mode": "FT8",
    "sstv_mode": "Robot 36",
    "prop_sfi": 0,           # solar flux last fetched or entered (0 = none yet)
    "prop_a": None,
    "prop_k": None,
    "prop_source": "",       # "noaa" | "manual"
    "prop_updated": 0,       # Unix time of those numbers
    "prop_auto": True,       # refresh from NOAA when the PROP page opens with stale numbers
    "prop_target": "",       # far end of the forecast path (grid)
    "prop_power": 100,       # watts assumed by the forecast
    "prop_long": False,      # forecast the long way round the globe instead of the short
    "wsjtx_feed": True,      # GRID page: also show what WSJT-X (or JTDX) is decoding
    "wsjtx_addr": "127.0.0.1:2237",    # where WSJT-X sends its reports (its UDP Server setting)
    "wsjtx_log": True,       # offer a contact saved in WSJT-X for the Hertzmes log (confirm popup)
    "grid_band": "",         # GRID page: band shown ("" = all)
    "grid_window": 3600,     # GRID page: how far back, seconds
    "grid_view": "heard",    # GRID page: "heard" (stations I hear) or "hears" (stations that hear me)
    "grid_alert_grid": False,    # say when a station is heard in a square that is not in the log
    "grid_alert_dxcc": False,    # say when a station is heard from a country that is not in the log
    "grid_alert_sound": False,   # a beep with each alert
    "grid_watch": "",        # callsigns, prefixes and squares always worth an alert
    "pskr_enabled": False,   # ask PSK Reporter who hears me (sends the callsign to pskreporter.info)
    "sstv_overlay": True,    # draw the callsign on pictures that are sent
    "js8_speed": "NORMAL",
    "js8_auto": False,       # answer SNR? / GRID? / INFO? / STATUS? / HEARING? automatically
    "js8_info": "",
    "js8_relay": True,       # with AUTO REPLY on: pass on ">" messages and hold "MSG TO:" mail
    "js8_hb_ack": False,     # with AUTO REPLY on: acknowledge heartbeats
    "js8_groups": "",        # groups this station belongs to, e.g. "@NET1 @ARES"
    "js8_status": "",
    "time_source": "system",  # system | ntp | gps | signals | manual
    "time_offset": 0.0,
    "gps_port": "",
    "gps_baud": 9600,
    "log_services": {},      # online logbook accounts (secrets are kept in secrets.json)
    "last_export_ts": 0,
    "winlink_host": "cms.winlink.org:8772",
    "winlink_link": "telnet",
    "winlink_target": "",
    "tnc_host": "127.0.0.1",      # where the VARA / ARDOP modem program runs
    "vara_ports": [8300, 8301],   # command, data
    "vara_bandwidth": "2300",     # 500, 2300 or 2750 (VARA HF)
    "ardop_ports": [8515, 8516],
    "rotor": {"type": "none", "port": "", "baud": 9600, "host": "127.0.0.1:4533"},
}


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "settings.json"
        self._d = dict(DEFAULTS)
        stored = load_json(self.path, {})
        if isinstance(stored, dict):
            self._d.update(stored)

    def get(self, key: str) -> Any:
        return self._d.get(key, DEFAULTS.get(key))

    def set(self, key: str, value: Any) -> None:
        if self._d.get(key) != value:
            self._d[key] = value
            save_json(self.path, self._d)
