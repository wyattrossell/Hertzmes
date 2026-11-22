# Hertzmes: notes for picking this project up again

Written 2026-11-21 when the project was about to move to another laptop on a USB stick.
Claude Code loads this file automatically when a session starts in this folder. The
session memory that used to hold these notes lived outside the project folder and did not
travel, so this file is now the only copy. Keep it current.

## The name

The user named the program **Hertzmes** on 2026-11-21. Until then it was called FieldDeck,
and everything was renamed that evening: the package (`hertzmes/`), the window title, the
data folder, the `HERTZMES_HOME` variable, `Documents\Hertzmes`, the scripts and documents.
Three things deliberately still say FieldDeck:
- The labels in `hertzmes/secure.py` (`_LABEL`). They are mixed into every derived key,
  key number, fingerprint, signature and the keystore check. Changing them would lock
  existing keystores and break traffic with any older copy. A test holds the old values.
- `config.OLD_NAME`: on the first start with no `%APPDATA%\Hertzmes`, an existing
  `%APPDATA%\FieldDeck` is copied across (and left in place).
- The on-air armor prefixes (`FDX` and the like) are unchanged for the same reason.
The project folder is still called `Radio tools`.

## First steps on a new computer

1. Install Python 3.11 or newer (3.12 was used) and tick "Add to PATH".
2. Delete the `.venv` folder if it came across on the USB stick: a virtual environment is
   tied to the computer it was made on. `run.bat` makes a fresh one on first start.
3. Start with `run.bat`. Tests: `.venv\Scripts\python.exe -m pytest tests` (273 passed on
   2026-11-21, about 45 seconds).
4. The operator's own data is NOT in this folder. It is in `%APPDATA%\Hertzmes`
   (`settings.json`, `presets.json`, `log.db`, `keystore.json`, `secrets.json`,
   `js8_inbox.json`, `winlink\`). On the OLD laptop that folder is still called
   `%APPDATA%\FieldDeck`: copy it to this computer under either name (the program adopts
   a `FieldDeck` folder on its first start) to keep the log, radio presets and keys.
   `secrets.json` (online-logbook passwords and API keys) is encrypted by Windows for
   the old login and cannot be read elsewhere: those have to be typed in again under
   LOG > ACCOUNTS.
5. `TACRX\` (a separate program of the user's, nothing to do with this one) used to sit
   in this folder. On 2026-11-21 the user said to delete it if unused; it was zipped to
   `Documents\TACRX-backup-2026-11-21.zip` on the new laptop first, because this drive
   has no recycle bin, and then removed. `Vertex Standard\` (the maker's CE59 / CE82
   radio programming software) and `OpenRotator-printed-parts-v0.2\` (STL files the user
   added that day) are the user's own reference files, kept and stored with the project.

Done on the new laptop, 2026-11-21 (project now at `D:\Radio tools`, which is a removable
USB drive): the old `.venv` was deleted and rebuilt on Python 3.14.7 (the only Python
installed here; 3.12 is not). All tests pass on it (295 by the end of that day, about
55 s). Neither `%APPDATA%\Hertzmes` nor `%APPDATA%\FieldDeck` existed here at that point:
the old laptop's log, presets and keys had not been copied across. In a VS Code terminal `python`
may resolve to `.venv\Scripts\python.exe`; the system one is
`%LOCALAPPDATA%\Programs\Python\Python314\python.exe`.

## Storage: git and GitHub (since 2026-11-21)

The project is a git repository, stored at the user's request in a PRIVATE GitHub
repository: `https://github.com/wyattrossell/Hertzmes` (branch `main`). Private because it
is for storage and because `Vertex Standard\` holds the maker's programs, which are not
ours to publish. Do not make it public without the user saying so, and not at all with
that folder in it.
- Everything in the folder is stored except `.venv`, caches and the user's data (which
  is not in the folder anyway). `.gitattributes` turns off all line-ending conversion,
  because several tests compare files byte for byte.
- Commits use the name `wyattrossell` and GitHub's no-reply address, set for this
  repository only (`git config user.email` here), so the user's real email is not
  published. A fresh clone needs the same two settings.
- This drive records no file owners, so git needed
  `git config --global --add safe.directory "D:/Radio tools"`. The same will be needed
  wherever the stick is mounted under another letter or on another computer.
- The laptop's stored GitHub login (Git Credential Manager) does the pushing; the `gh`
  program is not installed.
- Commit and push only when the user asks.

## What this is

Hertzmes: one touch-first Windows program for a ham radio station, meant to replace
JS8Call, WSJT-X, Winlink, VARA HF, FLdigi, Ham Radio Deluxe, CommTrak, propagation tools,
satellite trackers and rotor controllers. Python + PySide6 (QtWidgets), package
`hertzmes/`, tests in `tests/`, scripted screen checks in `devtools/ui_checks/`.
`README.md` describes every module and says what has and has not been verified.

## Standing requirements from the user (do not re-ask)

- HF, VHF and UHF radios; CAT and PTT for everything; auto-detect the radio or switch
  quickly with presets.
- Must work on a small touch screen such as the Panasonic FZ-M1 (7", 1280x800). The outer
  edge of such screens is less sensitive: keep touch targets off it. Check every screen at
  about 853x533 logical pixels, targets at least 44 px, inside the `edge_margin` setting.
- Efficient first; a "tactical" look is welcome.
- On-screen keyboard must be switchable (the user's FZ-M1 has a real keyboard).
- Every transmit path goes through `RigManager` PTT so the TX watchdog applies. Every
  free-text send path goes through `Ctx.protect_text`.
- Secured messaging (encryption and signing) is for military-type use outside normal
  amateur operation. The user understands the amateur rule: do not explain it again. It is
  OFF by default behind SETUP > SECURITY, the switch persists, and switching it on shows a
  disclaimer (civilian ham radio does not allow encryption, own risk, FCC rule and fines).
  When it is off the SECURE page is hidden. Arming encryption still shows its own warning
  and an always-visible ENCRYPTION ON indicator; every start begins in CLEAR (my choice).
  The fine amounts in the notice are the 2025 figures from 47 CFR 1.80 ($25,132 /
  $188,491). Confirmed 2026-11-21: there was no 2026 adjustment (FCC public notice
  DA 26-600, 17 June 2026: the 2025 amounts continue), and the notice says so. They
  normally change each January: check again in January 2027.
- Finished contacts go to the log only through the confirm-and-edit popup, never silently.
- The user's email, name and project details must not be sent to outside services.
- The user's radios (QRP Labs QMX, Xiegu X6100): transmit permission is per occasion. Do
  not key either in a new session unless told a dummy load or antenna is attached.
  `devtools/cat_check.py` is a CAT-only check that never keys
  (`cat_check.py COM10 xiegu-x6100 --mode`).

## State of the work (2026-11-21, evening, on the new laptop)

Built and tested against simulators or stand-ins: rig control and presets, logbook
(popup, ADIF export, uploads to QRZ / Club Log / eQSL / Wavelog / LoTW), station clock
(internet, GPS, decoded signals, manual), SAT, ROTOR, SECURE, on-screen keyboard, PSK31,
RTTY, FT8, FT4, JS8 (with inbox, relay, stored mail, heartbeat acks, groups, group mail,
QUERY CALL), SSTV, Winlink mail (telnet, VARA, ARDOP), PROP (MINIMUF 3.5 port, short and
long path, NOAA numbers, map), GRID (grid tracker, WSJT-X feed).

Checked on real hardware: the QMX (CAT, PTT into a dummy load, receive audio) and the
Xiegu X6100 (next section).

Never tried against the real thing: SSTV on the air, the five logbook uploads (QRZ and
Club Log request formats were written from memory because their docs could not be
fetched), JS8 relay / stored mail / groups / QUERY CALL against JS8Call itself, Winlink
against a real gateway, VARA / ARDOP against the real modems.

Still open:
- QMX S-meter scale (`SM;` gives `SM020;` on a dummy load, scale unknown) and split
  handling (only a warning is shown). Both need the QMX, which was not connected on
  2026-11-21.
- X6100: its S-meter scale, a real decode of its receive audio, and the SWR its screen
  shows into the dummy load (below). Tone transmission works.
- `OpenRotator.ino` still has not arrived (see Open Rotator).

Done on 2026-11-21 (evening), all with tests and a screen check:
- Rotator is turned to the rise bearing before a pass (`PREPOSITION_S`, 5 minutes, in
  `ui/pages_track.py`; my choice of lead time, and "active pass" still means above the
  horizon, so the tools stay usable while it waits). Check `13`.
- PROP long path: `prop.Path(..., long_path=True)`, the LONG button, setting `prop_long`.
  The short-path arithmetic is untouched (the reference test still passes); the long path
  is my extension of the control-point method and the README says so. Check `11`.
- JS8 groups (setting `js8_groups`, MY GROUPS box in the INBOX window), group mail and
  QUERY CALL, written from JS8Call's `mainwindow.cpp` (processCommandActivity) and
  `Inbox.cpp`, fetched again that day from raw.githubusercontent.com/js8call/js8call
  (not kept). Faithful to it even where it is noisy: every member of a group answers a
  group question, including NO to a group QUERY MSGS. Check `12`.

## GRID page: the grid tracker (built 2026-11-21, late evening)

The user likes GridTracker and asked for the same thing inside this program: "in addition
to WSJT-X I want my grid tracker to show all heard stations on a global map". I took that
as: a map of every station heard, fed both by this program's own decoding and by WSJT-X.
- `hertzmes/ui/pages_grid.py`: `GridMap` (pan and zoom world map of Maidenhead squares,
  band colours, new-square outline, night shading) and `GridPage` (roster, band and time
  filters, WSJT-X switch, PATH to the PROP page). It has its own GRID button on the rail.
- `hertzmes/wsjtx.py`: a listen-only reader of WSJT-X's UDP reports (heartbeat, status,
  decode), written from my knowledge of `NetworkMessage.hpp`; it never sends. Started by
  `Ctx.apply_wsjtx()` from `app.main`, NOT by `Ctx()` itself, so tests and screen checks
  never bind the real port 2237. Settings `wsjtx_feed` (on by default) and `wsjtx_addr`.
- `prop.HeardLog` now keeps EVERY decoded station, not only those with a locator: one
  without is placed by the last locator it sent (`grids`), or by the logbook's
  (`learn`, loaded in `Ctx`), or kept unplaced. `recent()` still returns only placed
  stations unless `located=False`, so the PROP map behaves as before.
- Tests `tests/test_wsjtx.py`, screen check `14`.
My choices, told to the user: one rail button more means that with secured messaging
switched on the rail holds eleven buttons, 41 px each on the FZ-M1 instead of 46 (the
stylesheet's floor for rail buttons is 36); the feed is on by default. Never run beside
a real WSJT-X.

The user then said to build "the other items" (2026-11-22, small hours), and they are:
- Countries: `hertzmes/dxcc.py` reads `hertzmes/cty.dat` (AD1C's country file, fetched
  from country-files.com that night, dated 20261114, bundled unchanged, credited in the
  README). The six WAE-only areas count as their DXCC parent. This basic file gives a
  big country ONE zone (United States = CQ 5) apart from callsigns it lists one by one,
  so zone counts are approximate; the README says so. A station with no locator is drawn
  on its country as a diamond, key `~PREFIX`, never as a square.
- `hertzmes/tracker.py`: `Worked` (award counts from the log: worked, not confirmed) and
  `Alerts` (new square, new country, watch list; each said once an hour; batched by `Ctx`
  into one banner 1.5 s after the first). Alerts are OFF by default (my choice: on an
  empty log everything is new). `HeardLog.listeners` is how `Ctx` hears each station.
- `hertzmes/pskreporter.py` and the HEARS ME view: OFF by default and opt-in, because
  it sends the callsign to pskreporter.info (the standing rule about not sending the
  user's details out). Callsign only, no `appcontact`, 5 minutes apart (`Pacer`), only
  while that view is on screen. One real query was made that night, about W1AW, to check
  the reply's layout: receivers can have names that are not callsigns (`any_name`).
- A contact logged in WSJT-X (message type 5) goes to `LogCoordinator.propose`, so the
  confirm popup rule holds. On by default (`wsjtx_log`).
- The page's WSJT-X switch moved into the OPTIONS window with the other switches.
Not built: confirmations (LoTW download), Worked All States, sending our decodes to PSK
Reporter.

## Xiegu X6100 (checked on the user's radio, 2026-11-21)

Its USB DEV socket is a hub with a WCH CH342 (VID 1A86, PID 55D2: two serial ports with
one serial number) and a C-Media sound card ("USB Audio Device"). On the user's radio:
- Interface 2 ("USB-Enhanced-SERIAL-B", COM10 that day) is CAT: CI-V, address A4h, 19200
  baud, no echo, answers the broadcast address.
- Interface 0 ("SERIAL-A", COM11) is the radio's Linux console at 115200 (banner
  "X6100 IU1WXY firmware 0.2", a log-in prompt). Never write to it: `detect.scan` probes
  the CAT port first and skips the console, `build_rig` refuses it, and a preset records
  `port_iface` so it follows the right port when Windows renumbers. Nobody logged in.
- For the first ten minutes or so after it was plugged in, the CAT port answered nothing
  at any baud, and then it simply started working. The cause was never found (the radio
  may still have been starting; Windows replaced its generic serial driver with WCH's at
  about the same time). If CAT is silent, wait and try again before suspecting the code.
- Differences from an Icom are in `XieguRig` (`rig/icom.py`) and repeated by `X6100Emu`
  in `tests/emulators.py`: set-mode needs a filter byte, no RTTY, the data flag's second
  byte selects the filter. `1C 00` PTT, `0F` split, `14 0A` power setting, `15 11` power
  meter, `15 12` SWR meter and `25`/`26` all answer; `21 00` (RIT) answers malformed.
- Verified through `RigManager`: auto-detect, tune, every mode, PTT, the TX watchdog,
  unkey on disconnect.
- Tone transmission WORKS: a 1500 Hz tone played to "Speakers (USB Audio Device)" (Windows
  endpoint at 47%, not muted) while keyed by CAT in USB data mode. With the radio's power
  at maximum the user read "real power, several watts" on the radio's screen.
- The CI-V meters are useless on this firmware, which misled me for hours: during that
  same transmission `15 11` (power) read 0 or 1, and `15 12` ("SWR") read 190 to 255,
  following the audio level and identical on 28, 14 and 7 MHz. At the power setting first
  found (`14 0A` = 25 of 255) power read 0. `15 13` is always 0120, `15 14` 0255,
  `15 15` 0198, `15 16` 0255. Do not judge a transmission by them: ask the user to read
  the radio's screen.
- The radio ignores CAT PTT while one of its own tool screens is open: it answers
  `1C 00 01` with FB and `1C 00` keeps reading 00, in every mode. Seen for certain with
  its SWR scan open (the radio sat on 26.504 MHz AM, power 127, while the user scanned),
  and almost certainly the cause of the "will not transmit at all" state earlier that
  evening, which a restart of the radio cleared. Check `1C 00` reads 01 after keying, and
  ask what is on the radio's screen, before suspecting anything else.
- I changed the radio's frequency and mode in the middle of the user's SWR scan once (the
  tone script sets them, then restores). Read the state first and do not touch a radio
  that is not where it was left.
- Still to note: the SWR the radio's screen shows into the dummy load.
- Because of this, `RigManager` now tells the operator when PTT is on but the radio
  reports receive (`NOT_TRANSMITTING`, after `PTT_CONFIRM_S`): at once for drivers with
  `ptt_readback` (only `XieguRig` so far, proven on the radio), and for other drivers
  once they have been seen to report transmit during that connection. It only warns; it
  does not unkey (my choice, to avoid cutting a real transmission short on a radio whose
  report lags).
- Receive audio from "Microphone (USB Audio Device)" arrives at about -71 dBFS rms on a
  dummy load: present, but nothing to decode, so the receive path is unproven.
- S-meter: `15 02` read 0013 on the dummy load and 0242 while transmitting; Icom's scale
  is applied and has not been compared with the radio's meter.

## Open Rotator (built 2026-11-21, simulated only)

The user is building an ESP32 rotator controller ("OpenRotator", firmware 1.0.0) for the
SATRAN mechanics they have assembled; the hardware is not finished, so everything is
tested against a simulated controller. The full specification the user gave is summarised
in `README.md` under Rotators and implemented in:

- `hertzmes/openrotator.py`: drivers. `OpenRotatorSerial` (USB, Bluetooth) extends the
  GS-232 backend; `OpenRotatorTcp` (WiFi, Ethernet) extends the rotctld backend. No third
  protocol, no azimuth wrap or flip logic (the controller does that itself). Also the `$`
  commands, `$STAT` parsing, refusal reasons, firmware version check.
- `hertzmes/openrotator_sim.py`: the pretend controller (`SimController`, `SimSerial`,
  `SimTcpServer`), used by tests and by the "Simulated controller" link in the app.
- `hertzmes/rotor.py`: `RotorManager` gained status polling every 5 s, refusal messages,
  battery warning, `tool()`, `simulate()`, `set_pass_active()`.
- `hertzmes/ui/pages_setup.py` (`RotorTab`: link picker), `hertzmes/ui/pages_track.py`
  (`RotorPage` status line and ROTATOR TOOLS dialog; `SatPage` sends a target every second
  for this rotator).

THE FIRMWARE FILE NEVER ARRIVED. The user said they were supplying `OpenRotator.ino`, but
it was not attached and was not on the old laptop. It belongs at
`firmware/OpenRotator/OpenRotator.ino`, unmodified. Until it is there the version check
has nothing to compare with (the app says so), and the simulator has not been compared
with the real firmware's replies. Ask the user for the file first thing.

Finished and passing: the tests in `tests/test_openrotator.py` and the screen check
`devtools/ui_checks/13_open_rotator.py`. The user was shown the plan and these defaults,
and did not object: one `host:port` box rather than two; "active pass" means ROTOR TRACK
is on and the satellite is above the horizon; the tools live in a dialog opened from the
ROTOR page. I added a fifth link, "Simulated controller", with SIM buttons in the tools
dialog (stall, low battery, no power, lose calibration), because the user said everything
has to be simulated for now.

Where the older rotator code did not fit the user's specification (told to the user):
- There was no slew to the start of a pass before the satellite rises. Added 2026-11-21
  for every rotator type (see State of the work).
- Other rotator types still send a tracking target only on a 2 degree change; only the
  Open Rotator gets one every second.
- The plain rotctld backend never reads the reply to `P` or `S`, and the plain GS-232
  backend drops to azimuth-only after one unreadable `C2` reply. Left as they were (the
  user said not to change existing types); the Open Rotator subclasses do it properly.
- There is no packaging step, so "include the firmware when packaged" has nothing to hook
  into yet; `openrotator.firmware_path()` already looks in a PyInstaller bundle first.

Next steps when the hardware exists: get the firmware file into place, read it and compare
its replies with `openrotator_sim.py`, then try each link for real (ask whether it is safe
to move the motors first).

## Working files that did not travel

The scripts used while building (patch scripts, the originals of the screen checks,
downloaded reference sources, screenshots) were in a temporary folder on the old laptop
and are gone. Nothing depends on them: every screen check was exported to
`devtools/ui_checks/01` to `13`, and edits to those are now made there directly (`14`
and later were written there in the first place).

## How to test here

- `pytest` covers the logic. The Qt interface is covered by the scripts in
  `devtools/ui_checks/` (see the README there). They use the built-in simulator, print
  `OK` or a traceback, and never touch the real settings.
- Run the real-time ones (04, 06, 08, 09, 11) one at a time: two starve each other.
- To drive the UI from a script: set `HERTZMES_HOME` to a fresh scratch folder,
  `widget.setAttribute(Qt.WA_DontShowOnScreen)`, `show()`, `grab()`. Modal dialogs block:
  press their buttons from a `QTimer.singleShot`. Make the exception hook call
  `os._exit(1)`.
- Checks that use secured messaging must set `secure_enabled` first; it is off by default.
- A JS8 screen test needs no audio: hand `Js8Panel._on_decoded` lists of `codec.Decoded`.
- FT8 test callsigns must be standard format (N0ABC, not N0CALL).
- Anything that saves pictures or exports must be pointed at a scratch folder; the
  defaults write to the user's real `Documents\Hertzmes`.
- In this Windows setup, Bash heredocs halve backslashes: create any script containing a
  backslash with the Write tool. Killing all `python.exe` is not allowed; find a stray
  test by its command line.

## Where the reference material came from

Nothing in the app needs these at run time; they were used to write or check the code.
- JS8 protocol and station behaviour: github.com/js8call/js8call (`varicode.cpp`,
  `mainwindow.cpp` processCommandActivity). GPLv3, which is why Hertzmes is GPLv3.
- FT8 tables and test recordings: ft8_lib (MIT). Winlink: wl2k-go (MIT).
- Propagation model: Debian's `minimuf` 3.5-2 source; its README example is the test.
- Solar numbers: `https://services.swpc.noaa.gov/text/wwv.txt`.
- Map outline: Natural Earth 110m land (public domain), stored as `hertzmes/land110.json`.
- ecfr.gov and QRZ's API pages refuse automated fetches; law.cornell.edu works.

## Rotator hardware background

The user assembled the mechanical part of a SATRAN rotator (satran.danaco.se: azimuth
360, elevation 0-90, small 3D-printed unit, parts no longer sold). They want a low-cost,
satellite-only controller. They are designing it outside this project (the OpenRotator
firmware above) and Hertzmes's side is the "Open Rotator" rotator type.
