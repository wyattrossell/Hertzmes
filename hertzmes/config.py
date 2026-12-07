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
    "license_class": "",     # US license class for the band plan: novice, technician, general, advanced, extra
    "grid": "",
    "theme": "tactical",
    "edge_margin": 16,       # px of dead border kept free of touch targets
    "fullscreen": False,
    "tx_timeout_s": 180,     # PTT watchdog
    "swr_protect": True,     # stop a transmission when the radio's SWR meter is at the top of its scale
    "sound_guard": True,     # put Windows' default speaker / microphone back when it has become a radio's interface
    "own_speaker": "",       # the computer's own speaker, by name ("" = not known yet)
    "own_microphone": "",    # the computer's own microphone
    "id_reminder_min": 10,   # remind the operator to give the callsign this often during speech (0 = never)
    "tmv71_rx_band": "A",    # TM-V71A: the band that receives (the satellite downlink); the other transmits
    "sat_rate_hz": 2,        # SAT page: how often the pass is worked out and the radio's Doppler corrected
    "secure_enabled": False,  # secured messaging (SECURE page); off until the operator accepts the notice
    "last_preset": "",
    "ptt_latch": False,
    "aprs_path": "WIDE1-1,WIDE2-1",   # digipeater path for packets sent from the PKT panel
    "aprs_ack": False,       # acknowledge packet messages addressed to this station (a transmission)
    "aprs_msgid": 0,         # number of the last packet message sent
    "gps_position": True,    # take the station's grid square from the GPS receiver when it has a fix
    "map_kinds": ["aprs", "ship", "plane", "balloon"],   # what the MAP page shows
    "map_style": "day",      # MAP page colours: "day" (a street map in daylight colours) or "dark"
    "map_air": False,        # MAP page: a HackRF listens on 1090 MHz for aircraft while the page is open
    "cw_wpm": 20,            # DIGI > CW sending speed
    "cw_hear": False,        # DIGI > CW: the received audio also on the computer's speaker
    "noise_reduction": True, # static taken out of what is heard on the speaker (never out of what is decoded)
    "decode_morse": False,   # decode Morse from what the SDR hears in USB / LSB (it prints nonsense on speech)
    "sdr_kind": "rtl",      # which receiver: "rtl" (RTL-SDR through rtl_tcp) or "hackrf"
    "sdr_hackrf": "",        # where hackrf_transfer is (the program or its folder); blank = look for it
    "sdr_addr": "127.0.0.1:1234",   # where rtl_tcp (the RTL-SDR's server) answers
    "sdr_gain": "auto",      # tuner gain in dB, or "auto"
    "sdr_ppm": 0,            # the dongle's frequency error, parts per million
    "sdr_quiet": 0.35,       # how steady the FM discriminator must be for the squelch to open (smaller = stricter)
    "sdr_squelch": True,    # voice through the SDR: silence instead of noise between signals
    "sdr_duplex": False,     # voice through the SDR: go on listening while talking (headphones)
    "repeater_bands": "2 m,70 cm",   # REPEATERS page: the bands searched
    "rotor_gps_position": False,   # take the station's position from a V2 rotator controller's GPS
    "rotor_north": 0.0,      # degrees to add to what the rotator says to get the true bearing (true-north correction)
    "aprs_digi": "",         # repeat packets heard: "" (off), "fill" (WIDE1-1 only) or "wide" (WIDEn-N too)
    "pkt_baud": 1200,        # DIGI > PKT speed: 1200 (AFSK) or 9600 (G3RUH, through a radio's 9600 data port)
    "sat_step": 5000,       # Hz: tuning step of a radio set by hand, for satellite dial prompts
    "sat_custom": {},        # satellite name -> the operator's own downlink, uplink, tone and mode
    "sat_radio": {},         # satellite name -> which of its transponders was chosen
    "osk": False,            # built-in on-screen keyboard
    "tx_auto_level": True,   # set the digital transmit audio from the radio's ALC meter, where it reports one
    "tx_level": 50,          # digital transmit audio level, percent
    "vox_lead_ms": 600,      # tone played first so a hand-tuned radio's own VOX has keyed before the message starts
    "digi_freq": 1000,       # audio frequency for keyboard modes, Hz
    "slot_freq": 1500,       # lowest transmit tone for FT8/FT4, Hz
    "digi_mode": "FT8",
    "sstv_mode": "Robot 36",
    "sstv_special": {},      # the operator's own SSTV frequency for special events: {"hz": ..., "mode": "USB"}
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
    "aprs_ssid": "",         # MAP page: what follows the callsign in packets sent ("" none, "-9" a car, "-7" a handheld)
    "aprs_symbol": "/-",     # ... the symbol this station is drawn with on other people's maps
    "aprs_comment": "Hertzmes",      # ... the words sent with its position
    "aprs_freq": 144390000,  # ... the APRS frequency (144.390 MHz in North America, 144.800 in Europe)
    "aprs_beacon_min": 10,   # ... minutes between positions when there is no GPS to pace them
    "aprs_spot": None,       # ... [lat, lon] tapped on the map as this station's place (None: GPS, else the grid square)
    "aprsis": False,         # the APRS internet feed: off unless switched on (it sends the callsign and a rough place)
    "aprsis_km": 150,        # ... how far round this station it asks for
    "aprsis_addr": "rotate.aprs2.net:14580",
    "fox_freqs": None,       # FOX page: the operator's saved frequencies, [{"name", "hz"}] (None = the two offered)
    "fox_tone": True,        # FOX page, hand-held: a tone that rises with the signal
    "scan_keep_s": 30,       # SCAN: seconds of what the receiver delivers kept in memory, to hear again when frozen
    "rig_fall_span": 3000,   # RIG page waterfall: Hz in view for a radio heard through a sound card
    "rig_fall_span_sdr": 240000,     # ... and for an SDR receiver
    "cw_pitch": 700,         # Hz a station on the dial frequency is heard at in CW (the radio's sidetone pitch)
    "grid_alert_sound": False,   # a sound with each alert
    "alert_sounds": {},      # the operator's own sound for an alert: kind -> {"name": as chosen, "file": the copy kept}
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
    "lotw_last_qsl": "",     # LoTW's own time stamp of the newest confirmation fetched (sent back next time)
    "lotw_checked": 0,       # when LoTW was last asked for confirmations (Unix time)
    "winlink_host": "cms.winlink.org:8772",
    "winlink_link": "telnet",
    "winlink_target": "",
    "tnc_host": "127.0.0.1",      # where the VARA / ARDOP modem program runs
    "vara_ports": [8300, 8301],   # command, data
    "vara_bandwidth": "2300",     # 500, 2300 or 2750 (VARA HF)
    "ardop_ports": [8515, 8516],
    # mail gateway (SETUP > GATEWAY): this station as the bridge between radio and e-mail
    "gateway_enabled": False,
    "gateway_stations": "",       # callsigns that may use it
    "gateway_senders": "",        # e-mail addresses whose mail may be put on the air ("@example.com" = all of it)
    "gateway_mail": {},           # address, user, smtp, imap (the password is kept in secrets.json)
    "gateway_net": "local",       # answer internet links: off | local (this computer) | lan (its network too)
    "gateway_port": 8772,
    "gateway_modem": "none",      # also answer calls through a modem: none | vara | ardop
    "gateway_modem_call": "",     # the callsign the modem answers to ("" = own callsign with -10)
    "gateway_js8": True,          # take "MSG EMAIL address text" on JS8
    "js8_gateway": "",            # in the field: the gateway last used for e-mail by JS8
    # direct mail (MSG page, the DIRECT links): station to station, no gateway
    "direct_answer": False,       # answer other stations' direct-mail calls
    "direct_net": "local",        # answer internet links: off | local (this computer) | lan (its network too)
    "direct_port": 8774,
    "direct_modem": "none",       # also answer calls through a modem: none | vara | ardop
    "direct_hosts": {},           # callsign -> the internet address last used for it
    "direct_target": "",          # the station last called
    "forms_hidden": [],           # standard forms taken off the FORMS list (their keys)
    "forms_group": "",            # the group of forms last looked at
    "packet_txdelay_ms": 400,     # flags sent before a packet-link frame: the transmitter and the far squelch settle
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
