"""Shared application state handed to every page."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from .. import (alertsound, aprs_sms, aprsis, capture, decoders, direct, dxcc, eventlog, gateway, idtimer, lotw, sdr, secure, sigstore, timesync, tracker,
                tracks, wsjtx)
from .. import audio as sound_devices
from .. import winsound
from ..rig import cm108
from ..audio import AudioEngine
from ..config import Settings
from ..geo import grid_to_latlon
from ..logbook import Logbook, Qso
from ..nicknames import Nicknames
from ..prop import HeardLog
from ..rig.manager import RigManager
from ..rig.presets import PresetStore
from ..rotor import RotorManager
from ..sat import Observer
from ..secretstore import SecretStore
from ..secure import KeyStore
from ..voice import VoiceLink
from . import theme
from .callbook import Callbook
from .logging_ui import LogCoordinator
from .time_ui import TimeManager


class Ctx(QObject):
    notify = Signal(str, str)          # text, "info" | "error"
    updateFound = Signal(object)       # an updates.Release newer than this copy: the operator is to be asked
    presetsChanged = Signal()
    settingsChanged = Signal(str)      # key
    protectionChanged = Signal()
    lotwUsersDone = Signal(str, bool)  # what fetching LoTW's user list came to; True if it worked
    nicknamesChanged = Signal()        # a nickname was set, changed or removed
    gatewayEvent = Signal(str)         # something the mail gateway did (from its own threads)
    directEvent = Signal(str)          # something direct mail did (from its own threads)
    directMail = Signal(str, str)      # a direct message arrived: from, subject (from a session thread)
    sdrError = Signal(str)             # the SDR receiver could not carry on (from its own thread)
    sdrState = Signal()                # the SDR receiver connected or lost its connection
    decodedText = Signal(str, int, str)   # a decoder produced text: kind, frequency Hz, the text
    positionHeard = Signal(str, object)   # a decoder heard where something is: "aprs" | "ship", its report
    tracksChanged = Signal()              # the MAP page has something new to draw
    airTable = Signal(object)             # the aircraft in range, about once a second (from the decoder's thread)
    pictureDone = Signal(str, str)        # a weather picture was made (path) or not ("", why), from its thread
    aprsInbox = Signal()                  # an APRS message for this station arrived, or one sent was acknowledged
    aprsAckWanted = Signal(str, str)      # sender, number: a numbered message for this station was heard (also a repeat)
    aprsNet = Signal(object, str)         # a report from the APRS internet feed (from its own thread), and its state text
    soundChoice = Signal(str, object, object)   # Windows uses a radio's device as its own: direction, that device, the choices

    def __init__(self):
        super().__init__()
        self.settings = Settings()
        self.presets = PresetStore()
        self.rig = RigManager(self.settings.get("tx_timeout_s"))
        self.rig.swr_protect = bool(self.settings.get("swr_protect"))
        # every tuning and PTT event, with the time, in radio_events.log
        self.events = eventlog.EventLog()
        self.rig.on_event = self.events.write
        # a reminder to give the callsign during speech keyed from this program
        self.ident = idtimer.IdReminder(self.settings.get("id_reminder_min"))
        self._speech = False
        self.rig.stateChanged.connect(self._ident_tick)
        self.rig.connectionChanged.connect(self._rig_setup)
        # Windows' default speaker and microphone kept off the radio (started by apply_sound_guard, not here)
        self.sound = winsound.Guard(self.settings.get, self.set, self._radio_sounds, self._radio_boxes)
        self._sound_on = False
        self._sound_told: set = set()
        self._sound_busy = False             # the window that asks is open: the timer's looks wait
        self._sound_timer = None
        self.rotor = RotorManager()
        self.rotor.correction = float(self.settings.get("rotor_north") or 0.0)
        from ..rig import hamlib_run             # where Hamlib's rigctld is, if the operator had to say

        hamlib_run.where = self.settings.get("hamlib_dir") or ""
        self.log = Logbook()
        self.keystore = KeyStore()
        self.secrets = SecretStore()         # passwords and API keys for online logbooks
        self.logger = LogCoordinator(self)
        self.callbook = Callbook(self)       # callsign lookups (HamQTH.com), asked for by the screens
        self.nicknames = Nicknames()         # the operator's own names for stations (never sent)
        self.nicknames.listeners.append(self.nicknamesChanged.emit)
        # this station as a bridge between radio and e-mail (started by apply_gateway, not here)
        self.gateway = gateway.Gateway(self.settings, self.secrets, on_event=self.gatewayEvent.emit,
                                       key_radio=self._gateway_ptt)
        # mail straight from station to station (answering is started by apply_direct, not here)
        self.direct = direct.Direct(self.settings, self.secrets, on_event=self.directEvent.emit,
                                    key_radio=self._gateway_ptt)
        self.direct.on_mail = lambda m: self.directMail.emit(m.sender, m.subject)
        self.directMail.connect(lambda who, subject: self.info(
            f"Direct mail from {self.nicknames.named(who)}: {subject[:60]}"))
        self.time = TimeManager(self)
        self.audio = AudioEngine()
        self.heard = HeardLog()              # every station decoded, for the PROP and GRID maps
        for q in self.log.entries():         # a station worked before is placed by its logged locator
            self.heard.learn(q.call, q.grid)
        self.heard_me = HeardLog()           # stations that reported hearing this one (PSK Reporter)
        self.wsjtx = wsjtx.Listener()        # what WSJT-X is decoding (started by apply_wsjtx)
        self.wsjtx.heard.connect(self._wsjtx_heard)
        self.wsjtx.logged.connect(self._wsjtx_logged)
        # what the log already holds, and which stations heard are worth an alert
        self.worked = tracker.Worked(dxcc.load())
        self.confirmed = tracker.Worked(dxcc.load())     # the same count, of contacts LoTW has confirmed
        self.alerts = tracker.Alerts(self.worked)
        # ARRL's list of LoTW users: read from the data folder off the GUI thread (it is large)
        self.lotw_users = lotw.Users()
        self._lotw_users_busy = False
        threading.Thread(target=self.lotw_users.load, name="lotw-users", daemon=True).start()
        self._alert_queue: list = []
        self._alert_timer = QTimer(self)
        self._alert_timer.setSingleShot(True)
        self._alert_timer.setInterval(1500)  # a slot's decodes arrive together: one banner for them all
        self._alert_timer.timeout.connect(self._tell_alerts)
        self.logger.changed.connect(self.reload_worked)
        self.reload_worked()
        self.apply_alerts()
        self.heard.listeners.append(self._station_heard)
        self.audio.error.connect(self.error)
        # speech through the computer, for a radio whose own sockets a sound interface has taken
        self.voice = VoiceLink()
        self.voice.error.connect(self.error)
        self.voice.denoise = bool(self.settings.get("noise_reduction"))
        self.rig.connectionChanged.connect(lambda on, _name: on or self.voice.stop())
        # an SDR receiver as the receive side of a preset: it follows the frequency the radio is on
        self.sdr = sdr.Receiver(self._sdr_source, self._sdr_settings,
                                on_error=self.sdrError.emit, on_state=self.sdrState.emit)
        self.sdrError.connect(lambda text: self.error(text[:1].upper() + text[1:]))
        self.sdr.demod.nfm.quiet = float(self.settings.get("sdr_quiet") or sdr.QUIET)
        self.audio.sdr = self.voice.sdr = self.sdr
        self.bookmarks = sigstore.Bookmarks()    # frequencies the operator has named
        self.activity = sigstore.Activity()      # every signal the SCAN page has found
        self.recorder = sigstore.Recorder()      # what the receiver delivers, kept for later
        self.messages = sigstore.Messages()      # text the decoders have produced
        # packet, weather alerts, ships and Morse, decoded from whatever the SDR is hearing
        self.tracks = tracks.Tracks()            # everything heard that says where it is, for the MAP page
        self.tracks.listeners.append(self.tracksChanged.emit)
        self.positionHeard.connect(self._position)
        self.pictureDone.connect(self._picture_done)
        # aircraft positions: a HackRF by itself on 1090 MHz, for the SCAN and MAP pages
        self.air_make = None                     # a stand-in source, set by checks
        self.air = decoders.Aircraft(self._air_source, self.airTable.emit, self.sdrError.emit)
        self.airTable.connect(lambda planes: self.tracks.planes(planes, timesync.now()))
        self.decoders = decoders.Bank(self.sdr, self.decodedText.emit,
                                      morse=lambda: bool(self.settings.get("decode_morse")),
                                      on_report=self.positionHeard.emit)
        self.decoders.fast_packet = lambda: int(self.settings.get("pkt_baud") or 1200) == 9600
        self.decoders.attach()
        # a radio's own sound card, while the DIGI page runs it: the same decoders listen there too
        # (NAVTEX and weather fax from an HF radio, packet and weather alerts from an FM one)
        self.audio.monitors.append(self._engine_heard)
        self._audio_holders: set = set()         # the pages that want the sound-card engine running
        self.clips = capture.Clips()             # the stretches listened to again on the SCAN page (ten kept)
        # APRS messages to and from this station (kept while the program runs), newest last:
        # {"when", "dir": "in" | "out", "call", "text", "msgid", "via", "acked"}
        self.aprs_mail: list = []
        self._aprs_seen: dict = {}               # (sender, number or text) -> when, so a repeat is not a new message
        self.aprs_feed = None                    # aprsis.Feed while the internet feed is on
        self.aprs_feed_state = "off"
        self.aprsNet.connect(self._aprs_net)
        self.decodedText.connect(self._decoded)
        self._sdr_mode = ""
        self._sdr_chosen = None                 # (radio mode, until when) of a mode just chosen for the SDR
        self.rig.stateChanged.connect(self._sdr_follow)
        # Transmit protection is never restored from disk: every session starts in CLEAR.
        self.protect = "clear"         # "clear" | "sign" | "encrypt"
        self.protect_key = ""
        self.colors = theme.colors(self.settings.get("theme"))
        self.rig.error.connect(self.error)
        self.rotor.error.connect(self.error)
        self.rotor.info.connect(self.info)
        self.rotor.telemetryChanged.connect(self.time.feed_rotator)

    def info(self, text: str) -> None:
        self.notify.emit(text, "info")

    def declination(self, tlm=None) -> float | None:
        """Degrees east of true north that a compass points here and now (None if the station's
        place is not known): at the rotator's GPS position when its telemetry has a fix, else
        at the GPS receiver's, else at the middle of the grid square."""
        from .. import geomag
        from ..geo import grid_to_latlon

        place = None
        if tlm is not None and tlm.fix and tlm.lat is not None and tlm.lon is not None:
            place = (tlm.lat, tlm.lon, (tlm.alt or 0.0) / 1000.0)
        elif getattr(self.time, "gps_fix", None):
            place = (*self.time.gps_fix, 0.0)
        else:
            try:
                place = (*grid_to_latlon(self.settings.get("grid") or ""), 0.0)
            except (ValueError, TypeError, IndexError):
                place = None
        if place is None:
            return None
        try:
            from ..timesync import now as station_now

            return geomag.declination(place[0], place[1], place[2], station_now())[0]
        except (OSError, ValueError):
            return None

    # ---- transmit sound level: each radio's own -------------------------------------------
    def tx_level(self) -> int:
        """Percent. Radios want very different levels (a TM-V71A's data socket is in its limiter above a
        few percent of what an FT-891 or a handheld takes), so the level belongs to the radio: the
        connected radio's own if it has one, else the general setting."""
        p = self.rig.preset if self.rig.connected else None
        own = int(getattr(p, "tx_level", 0) or 0) if p is not None else 0
        return own if own > 0 else int(self.settings.get("tx_level"))

    def set_tx_level(self, percent: int) -> None:
        """Kept with the connected radio; with none connected it is the general setting, which a radio
        that has no level of its own yet starts from."""
        p = self.rig.preset if self.rig.connected else None
        if p is not None and self.presets.get(p.name) is not None:
            p.tx_level = int(percent)                       # the manager's copy, should it be another object
            self.presets.set_tx_level(p.name, int(percent))
        else:
            self.set("tx_level", int(percent))

    # ---- the radio: what is set up on connecting, and the callsign reminder --------------
    def _rig_setup(self, connected: bool, _name: str) -> None:
        self._speech = False
        p = self.rig.preset
        if connected and p is not None:
            # it has connected: from now on it may be made a favourite (and the lists show the day)
            if self.presets.mark_connected(p.name, time.strftime("%Y-%m-%d")):
                self.presetsChanged.emit()
        if connected and p is not None and p.model.protocol == "tmv71":
            # which side of a two-band radio is the receiver (the downlink); the other is the uplink
            self.rig.do("set_rx_band", 1 if self.settings.get("tmv71_rx_band") == "B" else 0)
        if connected and self._sound_on:
            self.sound_guard()                   # a radio was just chosen: its sound devices count as a radio's now
        elif connected and p is not None and p.audio_out and p.audio_out == sound_devices.default_output():
            # Windows' own sounds (and this program's beeps) would go out through the radio; an
            # interface that keys on sound by itself (a Digirig Lite) would transmit them unasked
            self.error(f"Windows is using this radio's sound interface ({p.audio_out}) as its default speaker: "
                       "every Windows sound goes to the radio"
                       + (", and this interface keys the radio by itself when it hears sound"
                          if p.ptt == "cm108" else "")
                       + ". Make the computer's own speaker the default in Windows' sound settings.")

    # ---- Windows' default speaker and microphone, kept off the radio ------------------------
    def _radio_sounds(self) -> list:
        return [n for p in self.presets.presets for n in (p.audio_in, p.audio_out) if n and n != sdr.IN]

    def _radio_boxes(self) -> list:
        try:
            return [d.container for d in cm108.devices()]
        except Exception:
            return []

    def apply_sound_guard(self) -> None:
        """Start looking after Windows' default sound devices (called once the program is up;
        never by Ctx() itself, so that tests and screen checks leave the system alone)."""
        self._sound_on = True
        self.sound_guard()
        if self._sound_timer is None:
            self._sound_timer = QTimer(self)
            self._sound_timer.setInterval(4000)          # Windows changes the default when an interface is plugged in
            self._sound_timer.timeout.connect(self.sound_guard)
            self._sound_timer.start()

    def sound_guard(self) -> None:
        """One look: put Windows' default speaker and microphone back if they have become a
        radio's sound interface, or say what is needed. Each thing is said once."""
        if self._sound_busy:
            return
        self._sound_busy = True
        try:
            self._sound_look()
        finally:
            self._sound_busy = False

    def _sound_look(self) -> None:
        still = set()
        for f in self.sound.look():
            what = "speaker" if f.flow == winsound.OUT else "microphone"
            if f.kind == "fixed":
                self.info(f"Windows had made the radio's sound interface ({f.was.name}) its default {what}. "
                          f"Hertzmes has put it back to {f.now.name}.")
                continue
            key = (f.kind, f.flow, f.was.id)
            still.add(key)
            if key in self._sound_told:
                continue
            self._sound_told.add(key)            # before asking: the answer is given inside the call below
            if f.kind == "choose":
                self.soundChoice.emit(f.flow, f.was, f.choices)
            elif f.kind == "failed":
                self.error(f"Windows is using the radio's sound interface ({f.was.name}) as its default {what}, and "
                           f"would not let Hertzmes change it back to {f.now.name}: {f.why}. Change it in Windows' "
                           "sound settings.")
            else:
                self.error(f"Windows is using a radio's sound interface ({f.was.name}) as its default {what}"
                           + (": every Windows sound goes to the radio. " if f.flow == winsound.OUT else ". ")
                           + "Switch WINDOWS SOUND: KEEP OFF THE RADIO on in SETUP > STATION, or change it in "
                             "Windows' sound settings.")
        self._sound_told &= still                # what is no longer so may be said again another time

    def choose_own_sound(self, flow: str, name: str) -> bool:
        """The operator names the computer's own speaker or microphone: it is remembered and
        made Windows' default now."""
        what = "speaker" if flow == winsound.OUT else "microphone"
        try:
            ep = self.sound.choose(flow, name)
        except OSError as e:
            self.error(f"Could not make that the computer's {what}: {e}.")
            return False
        self.info(f"{ep.name} is now this computer's {what}, and Windows' default.")
        return True

    def own_sound(self, flow: str) -> str:
        """The computer's own speaker or microphone by name, for sound the operator hears or
        speaks ("" = whatever Windows' default is)."""
        name = self.settings.get(winsound.Guard.SETTING[flow]) or ""
        if not name:
            return ""
        ins, outs = sound_devices.list_devices()
        return name if name in (outs if flow == winsound.OUT else ins) else ""

    def speech_ptt(self, on: bool) -> None:
        """Said by the buttons that key the radio for speech (RIG page PTT, SAT page TALK)."""
        self._speech = bool(on)

    def _ident_tick(self, st) -> None:
        if self.ident.update(bool(st.ptt) and self._speech, time.monotonic()):
            call = self.settings.get("callsign")
            QApplication.beep()
            self.info("STATION ID: give your callsign" + (f" ({call})" if call else "")
                      + f" now. It is nearly {self.ident.period / 60:g} minutes since you began transmitting "
                        "or were last reminded.")

    def error(self, text: str) -> None:
        self.notify.emit(text, "error")

    def set(self, key: str, value) -> None:
        self.settings.set(key, value)
        if key == "theme":
            self.colors = theme.colors(value)
        elif key == "tx_timeout_s":
            self.rig.tx_timeout_s = value
        elif key == "swr_protect":
            self.rig.swr_protect = bool(value)
        elif key == "rotor_north":
            self.rotor.correction = float(value or 0.0)
        elif key == "id_reminder_min":
            self.ident.period = max(0.0, float(value or 0)) * 60.0
        elif key == "sdr_quiet":
            self.sdr.demod.nfm.quiet = float(value)
        elif key == "noise_reduction":
            self.voice.denoise = bool(value)
        self.settingsChanged.emit(key)

    # ---- stations heard by WSJT-X ------------------------------------------------
    def _wsjtx_heard(self, h) -> None:       # arrives here on the GUI thread
        self.heard.add(h.call, h.grid, h.snr, h.freq, h.mode, timesync.now(), "WSJT-X")

    def _wsjtx_logged(self, q) -> None:
        """A contact saved in WSJT-X is offered for this log too, through the usual popup."""
        if self.settings.get("wsjtx_log"):
            self.logger.propose(Qso(q.call, int(q.freq), q.mode, q.sent, q.rcvd, q.grid, q.name, q.comments,
                                    int(q.ts or timesync.now())), "LOGGED IN WSJT-X: CHECK AND SAVE")

    # ---- what is in the log, and alerts ------------------------------------------------
    def reload_worked(self) -> None:
        entries = self.log.entries()
        self.worked.load(entries)
        marks = self.log.confirmations()
        self.confirmed.load([q for q in entries if marks.get(q.id)])

    # ---- LoTW's list of users ---------------------------------------------------------
    def lotw_text(self, call: str) -> str:
        """A short phrase about a station and LoTW ("" until the user list has been fetched)."""
        return self.lotw_users.text(call, timesync.now())

    def fetch_lotw_users(self, only_if_stale: bool = False) -> bool:
        """Download ARRL's list of LoTW users (a few megabytes, no login). The outcome arrives as
        lotwUsersDone. With only_if_stale it is fetched only when the stored copy is over a week old."""
        if self._lotw_users_busy or (only_if_stale and not self.lotw_users.stale()):
            return False
        self._lotw_users_busy = True
        url = ((self.settings.get("log_services") or {}).get("lotw") or {}).get("users_url") or ""

        def work():
            try:
                n = self.lotw_users.fetch(url)
                text, ok = f"LoTW user list updated: {n:,} stations.", True
            except lotw.LotwError as e:
                text, ok = str(e), False
            except Exception as e:
                text, ok = f"the LoTW user list could not be stored: {e!r}", False
            self._lotw_users_busy = False
            self.lotwUsersDone.emit(text, ok)

        threading.Thread(target=work, name="lotw-users", daemon=True).start()
        return True

    def check_updates(self, force: bool = False) -> bool:
        """Ask GitHub whether a newer Hertzmes has been published (hertzmes/updates.py), on a thread of
        its own, at every start. When there is one, and the operator has not put the reminder off
        (`update_snooze_until`), `updateFound` carries it to the window that asks: install now, or
        later. Forced, it says whatever came of it. Called from app.main, never from Ctx()."""
        import time

        from .. import updates
        if not force and not self.settings.get("update_check"):
            return False
        self.settings.set("update_checked_ts", int(time.time()))
        url = self.settings.get("update_url") or ""

        def work():
            try:
                release = updates.latest(url)
            except updates.UpdateError as e:
                if force:
                    self.notify.emit(f"Could not look for a newer version: {e}", "error")
                return
            if updates.wanted(release, 0 if force else self.settings.get("update_snooze_until") or 0, time.time()):
                self.updateFound.emit(release)
            elif force:
                self.notify.emit(updates.words(release) or f"This is the newest Hertzmes ({updates.__version__}).",
                                 "info")

        threading.Thread(target=work, name="updates", daemon=True).start()
        return True

    def lotw_in_use(self) -> bool:
        """True once the operator has filled in anything for LoTW under LOG > ACCOUNTS."""
        cfg = self.logger.services().get("lotw") or {}
        return bool(cfg.get("location") or cfg.get("user"))

    def apply_alerts(self) -> None:
        s = self.settings
        self.alerts.new_grid = bool(s.get("grid_alert_grid"))
        self.alerts.new_dxcc = bool(s.get("grid_alert_dxcc"))
        self.alerts.set_watch(s.get("grid_watch") or "")

    def _station_heard(self, spot) -> None:
        due = self.alerts.check(spot, timesync.now())
        if due:
            self._alert_queue.extend(due)
            if not self._alert_timer.isActive():
                self._alert_timer.start()

    def _tell_alerts(self) -> None:
        due, self._alert_queue = self._alert_queue, []
        if not due:
            return
        if self.settings.get("grid_alert_sound"):
            kinds = {a.kind for a in due}            # one sound for the lot: the one that matters most
            self.play_alert(next(k for k in ("watch", "dxcc", "grid", "") if k in kinds or not k))
        self.info(tracker.summarise(due))

    def play_alert(self, kind: str) -> None:
        """The operator's own sound for an alert, on the computer's own speaker; the ordinary
        beep when none was chosen or it cannot be played."""
        chosen = (self.settings.get("alert_sounds") or {}).get(kind) or {}
        if not (chosen.get("file") and alertsound.play(chosen["file"], self.own_sound(winsound.OUT))):
            QApplication.beep()

    def play_sound(self, samples, rate: int) -> bool:
        """Play sound on the computer's own speaker (never a radio's). False, with a banner, if it
        cannot be played."""
        try:
            alertsound.player(samples, int(rate), self.own_sound(winsound.OUT))
            return True
        except Exception as e:
            self.error(f"The sound could not be played on this computer's speaker: {e}")
            return False

    def stop_sound(self) -> None:
        try:
            alertsound.stopper()
        except Exception:
            pass

    def set_alert_sound(self, kind: str, path: str) -> str:
        """Take a file as the sound for an alert ("" = back to the beep). Returns "" or why not."""
        sounds = dict(self.settings.get("alert_sounds") or {})
        if not path:
            sounds.pop(kind, None)
        else:
            try:
                kept = alertsound.adopt(path, kind)
            except (ValueError, OSError) as e:
                return str(e)
            import os
            sounds[kind] = {"name": os.path.basename(path), "file": str(kept)}
        self.set("alert_sounds", sounds)
        return ""

    def apply_wsjtx(self) -> None:
        """Start or stop listening to WSJT-X as the settings say."""
        if self.settings.get("wsjtx_feed"):
            self.wsjtx.start(self.settings.get("wsjtx_addr") or wsjtx.DEFAULT_ADDRESS)
        else:
            self.wsjtx.stop()

    # ---- mail gateway -------------------------------------------------------------------
    def apply_gateway(self) -> None:
        """Start, stop or restart the mail gateway as the settings say."""
        self.gateway.apply()

    def apply_direct(self) -> None:
        """Start, stop or restart answering direct-mail calls as the settings say."""
        self.direct.apply()

    def _gateway_ptt(self, on: bool) -> None:
        """The gateway's modem keys the radio through the rig manager, so the TX watchdog applies."""
        rig = self.rig
        if rig.connected and rig.preset and rig.preset.ptt != "none":
            rig.set_ptt(on)

    def set_voice(self, on: bool) -> bool:
        """Hear the connected radio on the computer's speaker and speak to it through the
        computer's microphone (which is passed on only while a TALK or PTT button is held)."""
        if not on:
            self.voice.stop()
            return True
        p = self.rig.preset if self.rig.connected else None
        if p is None:
            self.error("Connect a radio first.")
            return False
        if p.model.protocol == "sim":
            self.error("The simulator has no sound devices to listen to.")
            return False
        self.voice.squelch = bool(self.settings.get("sdr_squelch"))
        self.voice.duplex = bool(self.settings.get("sdr_duplex"))
        if p.model.protocol == "sdr":            # a receiver by itself: nothing to talk into
            return self.voice.start(sdr.IN, "", speaker=self.own_sound(winsound.OUT), listen_only=True)
        return self.voice.start(p.audio_in, p.audio_out, mic=self.own_sound(winsound.IN),
                                speaker=self.own_sound(winsound.OUT))

    # ---- APRS messages, and the internet feed ----------------------------------------------------------
    def aprs_call(self) -> str:
        """The callsign packets are sent under: the station's, with the APRS suffix chosen."""
        call = (self.settings.get("callsign") or "").upper().strip()
        ssid = (self.settings.get("aprs_ssid") or "").strip()
        return call + ssid if call and "-" not in call else call

    @staticmethod
    def same_aprs(call) -> str:
        """A callsign as APRS compares it: capitals, and K1ABC-0 is K1ABC."""
        call = (call or "").upper().strip()
        return call[:-2] if call.endswith("-0") else call

    def aprs_heard(self, rep, via: str = "radio") -> bool:
        """A packet without a position (a message or its acknowledgement), from any decoder or
        the internet feed. True when it is a new message for this station."""
        # Whole callsigns, suffix and all: KN4VFF-3 (the operator's telephone, say) is another
        # station than KN4VFF, and a message between the two is a message like any other.
        me = self.same_aprs(self.aprs_call())
        to = self.same_aprs(rep.addressee)
        frm = self.same_aprs(rep.source)
        if not me or to != me or frm == me:
            return False
        now = timesync.now()
        self.aprs_note(f"IN  {via:<8} {frm}>{to} " + (f"{rep.kind}{rep.msgid}" if rep.kind != "message" else
                       f"{rep.text!r} number={rep.echo or '-'}") + (f" via gateway {rep.gate}" if rep.gate else ""))

        def have(number: str, kind: str = "ack") -> None:
            for m in self.aprs_mail:
                if m["dir"] == "out" and m["msgid"] == number and self.same_aprs(m["call"]) == frm \
                        and not m["acked"]:
                    m["acked"] = True
                    self.info(f"{frm} has your message {number}." if kind == "ack" else
                              f"{frm} refused your message {number}.")
                    self.aprsInbox.emit()

        if rep.kind in ("ack", "rej"):
            have(rep.msgid, rep.kind)
            return False
        if rep.kind != "message":
            return False
        if rep.reply_ack:                        # "{AB}07": it has our 07, said inside its own message
            have(rep.reply_ack)
        key = (frm, rep.msgid or rep.text)
        self._aprs_seen = {k: t for k, t in self._aprs_seen.items() if now - t < 600}
        again = key in self._aprs_seen           # the sender repeats it until it hears an acknowledgement
        self._aprs_seen[key] = now
        if rep.msgid:                            # a repeat wants its answer as well: the first may have been lost
            self.aprsAckWanted.emit(frm, rep.echo or rep.msgid)     # the number field repeated exactly
        if again:
            return False
        text = rep.text or ""
        finding = self.inspect(text)
        if finding and finding.opened:
            text = f"{text}   [{'DECRYPTED' if finding.kind == 'decrypted' else 'AUTHENTIC'}: {finding.text}]"
        self.aprs_mail.append({"when": now, "dir": "in", "call": frm, "text": text, "msgid": rep.msgid or "",
                               "via": via, "acked": False})
        del self.aprs_mail[:-200]
        self.play_alert("message")
        phone = aprs_sms.parse(text) if aprs_sms.is_gateway(frm) else None
        if phone:
            who = aprs_sms.Phones(self.settings).named(phone[0])
            self.info(f"Text from the telephone {who}: {phone[1]}")
        else:
            self.info(f"APRS message from {self.nicknames.named(frm)}: {text}"
                      + (" (by the internet feed)" if via != "radio" else ""))
        self.aprsInbox.emit()
        return True

    def aprs_note(self, text: str) -> None:
        """One line in aprs_messages.log (data folder): every message and acknowledgement to or
        from this station, as it was understood, so that what another make of radio or program
        really sends can be looked at afterwards."""
        log = getattr(self, "_aprs_log", None)
        if log is None:
            from .. import config
            log = self._aprs_log = eventlog.EventLog(config.data_dir() / "aprs_messages.log")
        log.write(text)

    def aprs_sent(self, to: str, text: str, msgid: str) -> None:
        self.aprs_mail.append({"when": timesync.now(), "dir": "out", "call": to.upper(), "text": text,
                               "msgid": msgid, "via": "radio", "acked": False})
        del self.aprs_mail[:-200]
        self.aprsInbox.emit()

    def apply_aprsis(self) -> None:
        """Start or stop the APRS internet feed as the settings say. Receive only: it logs in
        with the callsign and asks for stations round a place rounded to a tenth of a degree
        (about ten kilometres); nothing else is ever sent. Called from app.main and from the
        MAP page's switch, never from Ctx() itself."""
        if self.aprs_feed is not None:
            self.aprs_feed.stop()
            self.aprs_feed = None
        self.aprs_feed_state = "off"
        obs = self.observer()
        call = (self.settings.get("callsign") or "").strip()
        if not self.settings.get("aprsis"):
            return
        if not call or obs is None:
            self.aprs_feed_state = "needs your callsign and grid locator (SETUP > STATION)"
            return
        try:
            host, port = sdr.parse_addr(self.settings.get("aprsis_addr") or "rotate.aprs2.net:14580")
            self.aprs_feed = aprsis.Feed(call, obs.lat, obs.lon, float(self.settings.get("aprsis_km") or 150),
                                         host=host, port=port,
                                         on_report=lambda rep, line: self.aprsNet.emit(rep, ""),
                                         on_state=lambda text: self.aprsNet.emit(None, text))
            self.aprs_feed.start()
        except (ValueError, OSError, sdr.SdrError) as e:
            self.aprs_feed, self.aprs_feed_state = None, f"could not start: {e}"

    def _aprs_net(self, rep, state: str) -> None:        # on the GUI thread
        if rep is None:
            self.aprs_feed_state = state
            self.tracksChanged.emit()
            return
        if rep.lat is not None:
            self.tracks.aprs(rep, timesync.now())
        elif rep.kind in ("message", "ack", "rej"):
            self.aprs_heard(rep, via="internet")

    def hold_audio(self, who: str) -> None:
        """A page is using the sound-card engine (it starts the engine itself)."""
        self._audio_holders.add(who)

    def release_audio(self, who: str) -> None:
        """A page no longer needs the engine: it stops once no page does. (When one page takes
        over from another, the new one is shown before the old one is hidden.)"""
        self._audio_holders.discard(who)
        if not self._audio_holders:
            self.audio.stop()

    def _engine_heard(self, block) -> None:          # the sound-card engine's thread
        if self.sdr_rx() or not self.rig.connected:       # the SDR's audio already reaches them directly
            return
        st = self.rig.state
        mode = self._DEMOD.get(st.mode.value if st.mode else "", "")
        if mode:
            self.decoders.heard(block, st.freq, mode)

    def _save_fax(self, image) -> None:
        """A weather chart from the decoders: saved as a picture in the data folder."""
        import numpy as np
        from PySide6.QtGui import QImage

        from .. import config

        folder = config.data_dir() / "pictures"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("fax-%Y%m%d-%H%M%S.png", time.gmtime(timesync.now()))
        a = np.ascontiguousarray(image, dtype=np.uint8)
        q = QImage(a.data, a.shape[1], a.shape[0], a.shape[1], QImage.Format_Grayscale8)
        if q.save(str(path)):
            self.info(f"Weather fax chart saved: {path}")
        else:
            self.error(f"The weather fax chart could not be written to {path}.")

    def _position(self, kind: str, report) -> None:
        """A report with a position, from any decoder (on the GUI thread)."""
        if kind == "fax":
            self._save_fax(report)
            return
        now = timesync.now()
        if kind == "aprs-msg":
            self.aprs_heard(report)
            return
        if kind == "aprs":
            self.tracks.aprs(report, now)
        elif kind == "ship":
            self.tracks.ship(report, now)
        elif kind == "balloon":
            self.tracks.sonde(report, now)

    def _air_source(self):
        if self.air_make is not None:
            return self.air_make()
        return sdr.HackRfRaw(sdr.find_hackrf(self.settings.get("sdr_hackrf") or ""), decoders.ADSB_HZ,
                             decoders.ADSB_RATE)

    def make_picture(self, iq_path) -> None:
        """Make a weather picture from a recorded Meteor pass, on a thread of its own. The picture is
        saved beside the recording as a PNG; pictureDone says how it went."""
        def work():
            try:
                from .. import meteor
            except ImportError:
                self.pictureDone.emit("", "The Meteor picture decoder is not part of this version yet; the "
                                          "recording is kept, so the picture can be made later.")
                return
            try:
                image, status = meteor.picture_from_recording(str(iq_path), sdr.RATE)
            except Exception as e:
                self.pictureDone.emit("", f"No picture could be made from {iq_path.name}: {e}")
                return
            if image is None:
                self.pictureDone.emit("", f"No picture in that recording: {status}")
                return
            out = iq_path.with_suffix(".png")
            self.pictureDone.emit(str(out), status)
            self._pictures[str(out)] = image

        self._pictures = getattr(self, "_pictures", {})
        threading.Thread(target=work, name="meteor", daemon=True).start()

    def _picture_done(self, path: str, status: str) -> None:
        """On the GUI thread: write the PNG (Qt does it) and say so."""
        image = self._pictures.pop(path, None) if path else None
        if image is None:
            self.error(status)
            return
        from PySide6.QtGui import QImage

        import numpy as np
        a = np.ascontiguousarray(image)
        if a.ndim == 2:
            q = QImage(a.data, a.shape[1], a.shape[0], a.shape[1], QImage.Format_Grayscale8)
        else:
            q = QImage(a.data, a.shape[1], a.shape[0], 3 * a.shape[1], QImage.Format_RGB888)
        if q.save(path):
            self.info(f"Weather picture saved: {path} ({status})")
        else:
            self.error(f"The weather picture could not be written to {path}.")

    def start_aircraft(self) -> bool:
        """Put the HackRF on 1090 MHz (it cannot listen anywhere else meanwhile)."""
        if self.settings.get("sdr_kind") != "hackrf":
            self.error("Aircraft positions need a HackRF (SETUP > SDR): they are sent on 1090 MHz, "
                       "two million pulses a second.")
            return False
        if not self.air.running:
            self.set_voice(False)                # one program at a time has the HackRF
            obs = self.observer()
            self.air._pos = (obs.lat, obs.lon) if obs else None
            self.air.start()
        return True

    def _decoded(self, kind: str, freq: int, text: str) -> None:
        """A decoder produced something (this runs on the GUI thread): keep it, and make sure a
        weather alert is seen whatever screen is showing."""
        self.messages.add(kind, freq, text, timesync.now())
        if kind == "ALERT":
            QApplication.beep()
            self.error(f"WEATHER RADIO ALERT on {freq / 1e6:.3f} MHz: {text}")

    # ---- SDR receiver -------------------------------------------------------------------
    def _sdr_source(self):
        if self.settings.get("sdr_kind") == "hackrf":
            return sdr.HackRf(sdr.find_hackrf(self.settings.get("sdr_hackrf") or ""))
        return sdr.RtlTcp(*sdr.parse_addr(self.settings.get("sdr_addr")))

    def _sdr_settings(self) -> dict:
        gain = self.settings.get("sdr_gain")
        try:
            gain = None if gain in ("auto", "", None) else float(gain)
        except (TypeError, ValueError):
            gain = None
        return {"gain": gain, "ppm": int(self.settings.get("sdr_ppm") or 0)}

    def sdr_rx(self) -> bool:
        """True when the connected radio's preset receives through the SDR."""
        p = self.rig.preset if self.rig.connected else None
        return bool(p and p.rx_in == sdr.IN)

    _DEMOD = {"FM": sdr.NFM, "DATA-FM": sdr.NFM, "AM": sdr.AM, "USB": sdr.USB, "DATA-U": sdr.USB,
              "LSB": sdr.LSB, "DATA-L": sdr.LSB, "CW": sdr.USB, "CW-R": sdr.LSB}

    def _sdr_follow(self, st) -> None:
        """The SDR listens where the radio is, and in its mode. Broadcast FM is not a mode a
        radio has, so it is chosen on the SCAN page and kept until the radio's mode changes."""
        if st.freq:
            self.sdr.set_freq(st.freq)
        mode = st.mode.value if st.mode else ""
        if self._sdr_chosen is not None:
            # a listening mode was just chosen on the SCAN page: the radio's mode is on its way
            # to match, and what it reports until then must not undo the choice
            want, until = self._sdr_chosen
            if mode == want or time.monotonic() > until:
                self._sdr_chosen = None
                self._sdr_mode = mode
            return
        if mode != self._sdr_mode:
            self._sdr_mode = mode
            want = self._DEMOD.get(mode)
            if want and not (want == sdr.NFM and self.sdr.mode == sdr.WFM):
                self.sdr.set_mode(want)

    def set_sdr_mode(self, mode: str) -> None:
        """Choose how the SDR listens (sdr.MODES) and put the radio in the mode that goes with it."""
        from ..rig import Mode

        rig_mode = {sdr.NFM: Mode.FM, sdr.WFM: Mode.FM, sdr.AM: Mode.AM, sdr.USB: Mode.USB,
                    sdr.LSB: Mode.LSB}.get(mode)
        if rig_mode is None:
            return
        self.sdr.set_mode(mode)
        if self.rig.connected:
            self._sdr_chosen = (rig_mode.value, time.monotonic() + 1.5)
            self.rig.set_mode(rig_mode)

    def nr_button(self):
        """An NR switch for a page that plays sound to the speaker. Every one of them shows, and
        sets, the same setting: static taken out of what is heard, never out of what is decoded."""
        from .widgets import button

        b = button("NR", checkable=True)
        b.setChecked(bool(self.settings.get("noise_reduction")))
        b.setToolTip("Noise reduction for what you hear")
        b.toggled.connect(lambda on: self.settings.get("noise_reduction") != on and self.set("noise_reduction", bool(on)))
        self.settingsChanged.connect(lambda key: key == "noise_reduction"
                                     and b.setChecked(bool(self.settings.get("noise_reduction"))))
        return b

    def observer(self) -> Observer | None:
        try:
            lat, lon = grid_to_latlon(self.settings.get("grid"))
        except ValueError:
            return None
        return Observer(lat, lon)

    # ---- transmit protection ---------------------------------------------------
    @property
    def secure_enabled(self) -> bool:
        """Secured messaging is an opt-in feature (SETUP > SECURITY)."""
        return bool(self.settings.get("secure_enabled"))

    def set_secure_enabled(self, on: bool) -> None:
        if not on:                     # switching the feature off drops everything it holds
            self.set_protection("clear")
            self.keystore.lock()
        self.set("secure_enabled", bool(on))

    def inspect(self, text: str):
        """Look for encrypted or signed traffic in received text (None when the feature is off)."""
        if not self.secure_enabled:
            return None
        # the keys of the keystore, and the key shared with each station met by direct mail
        return secure.inspect_line({**self.direct.reading_keys(), **self.keystore.keys}, text)

    def set_protection(self, mode: str, key_name: str = "") -> None:
        if not self.secure_enabled:
            mode = "clear"
        if mode != "clear" and key_name not in self.keystore.keys:
            mode, key_name = "clear", ""
        if mode == "clear":
            key_name = ""
        if (mode, key_name) != (self.protect, self.protect_key):
            self.protect, self.protect_key = mode, key_name
            self.protectionChanged.emit()

    def protect_text(self, text: str) -> str:
        """Apply the armed protection to an outgoing message."""
        if self.protect == "clear" or not self.secure_enabled:
            return text
        key = self.keystore.keys.get(self.protect_key)
        if key is None:
            self.set_protection("clear")
            raise secure.SecureError("protection key is no longer loaded - nothing was sent")
        if self.protect == "encrypt":
            return secure.encrypt(key, text)
        return secure.sign(key, text)

    def shutdown(self) -> None:
        srv = getattr(self, "forms_server", None)      # the page server for forms, if one was started
        if srv is not None:
            srv.close()
        if self.aprs_feed is not None:
            self.aprs_feed.stop()
        from .. import cluster               # the DX cluster's connection, if the SPOTS page started one
        cluster.stop(self)
        dial = getattr(self, "knob", None)   # the tuning knob and foot switch: lets go of the transmitter
        if dial is not None:
            dial.close()
        self.gateway.stop()
        self.direct.stop()
        self.wsjtx.stop()
        self.time.shutdown()
        self.voice.stop()
        self.audio.stop()
        self.decoders.stop()
        self.air.stop()
        self.sdr.stop()
        self.recorder.stop()
        self.activity.save(force=True)
        self.rig.shutdown()
        self.rotor.shutdown()
