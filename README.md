# Hertzmes

One touch-first program for running an amateur radio station: rig control, digital
modes, pictures, mail, logging, propagation, satellite tracking, rotator control and
message protection. Built for small rugged tablets such as the
Panasonic FZ-M1 (7", 1280x800).

## Run

Double-click `run.bat` (first run installs the dependencies), or:

    .venv\Scripts\python.exe -m hertzmes

Tests: `.venv\Scripts\python.exe -m pytest tests`

Scripted checks of the real interface against the simulator are in `devtools/ui_checks`
(see the README there).

Settings, presets, keys and the log live in `%APPDATA%\Hertzmes`.

Hertzmes was called FieldDeck until November 2026. A computer that still has a
`%APPDATA%\FieldDeck` folder keeps its log, presets and keys: on its first start under
the new name the program copies that folder to `%APPDATA%\Hertzmes` and leaves the old
one where it is. Keys made under the old name work unchanged.

Also in this folder, and not part of the program: `Vertex Standard/` (the maker's CE59
and CE82 programming software for Vertex radios) and `OpenRotator-printed-parts-v0.2/`
(3D-print files for the Open Rotator).

## What works now

| Module | Status |
| --- | --- |
| RIG | Frequency, band, mode, S-meter, PTT (CAT / RTS / DTR), TX watchdog |
| SETUP | Radio presets, serial auto-detect, station details, themes, touch dead-border, time source |
| LOG | Confirm-and-edit popup after each contact, ADIF export, upload to QRZ, Club Log, eQSL, Wavelog/Cloudlog and LoTW |
| SAT | Pass prediction, live az/el, Doppler-corrected downlink to the rig, rotor tracking (the antenna is turned to the rise bearing five minutes before a pass) |
| ROTOR | Yaesu GS-232A/B, Hamlib rotctld, Open Rotator (USB, Bluetooth, WiFi, Ethernet), tap-the-compass pointing |
| DIGI | Waterfall; FT8 and FT4 with automatic contact sequencing and logging; JS8 (JS8Call-compatible) messaging with inbox, relay, stored mail and groups; PSK31 and RTTY keyboard modes; SSTV pictures |
| MSG | Winlink mail: inbox/outbox/sent, compose, send-receive over internet (telnet) or a VARA / ARDOP modem |
| SECURE | Off until enabled in SETUP > SECURITY. AES-256-GCM encryption, readable signed messages, passphrase-protected keystore |
| Keyboard | Built-in on-screen keyboard, switched with the KBD button |
| PROP | Solar flux, A and K from NOAA or entered by hand; day/night map; band-by-hour forecast for a path, short way or long way round; stations heard |
| GRID | Every station heard, on a world map of grid squares, with a roster: from Hertzmes's own FT8, FT4 and JS8 decoding and from WSJT-X; new squares and countries marked, alerts and a watch list, award counts from the log, who hears you (PSK Reporter), contacts logged in WSJT-X offered for this log |

## Radios

Native drivers: Icom CI-V, Yaesu "new CAT" (FT-991A/891/710, FTDX series), Yaesu
FT-817/818/857/897, Kenwood, Elecraft, QRP Labs QMX/QDX, Xiegu X6100. Anything else works
through Hamlib `rigctld`. `devtools/cat_check.py` checks CAT on a connected radio without ever
keying it.
The built-in SIMULATOR preset exercises every screen with no radio attached.

The QRP Labs QMX driver has been checked on a real radio (auto-detect, frequency, mode,
CAT PTT, receive audio and a tone transmission into a dummy load). The Xiegu X6100 driver
has been checked on a real radio too (see below). The other drivers are verified against
protocol emulators in `tests/` only. Test PTT into a dummy load the first time you key a
new radio. If the radio is in split, the status strip shows a red SPLIT warning: it will
transmit on its other VFO, not on the frequency displayed. Split is read from QRP Labs,
Kenwood, Xiegu and newer Icom radios; older Icoms cannot be asked.

### Xiegu X6100

Plug a USB cable into the radio's DEV socket. Windows shows two serial ports and a "USB
Audio Device". AUTO-DETECT finds the radio and picks the right port; by hand, choose maker
Xiegu, model X6100, 19200 baud, PTT by CAT command, and the second of the two ports (the
one Windows calls "SERIAL-B"). The first port is the radio's own system console: Hertzmes
never probes it and refuses to connect to it.

Checked on a real X6100 (2026-11-21, firmware banner "X6100 IU1WXY firmware 0.2"), on a
dummy load: auto-detect, frequency, every mode the radio has (LSB, USB, CW, CW-R, AM, FM
and the data versions), split read-back, CAT PTT on and off, the transmit watchdog, and
unkeying when the program disconnects. What differs from an Icom, and is handled: the
radio ignores a mode change that does not name a filter, and it has no RTTY mode (RTTY
on the RIG page is refused with a message; the DIGI page's RTTY is sent as audio and does
not need it).

A 1500 Hz test tone sent to its USB sound card in USB data mode, keyed by CAT, put out
real power: the operator read several watts on the radio's own screen with its power set
to maximum. The power and SWR numbers the radio gives over CAT are not usable on this
firmware (power read 0 or 1 during that transmission, and the "SWR" number followed the
audio level, the same on every band), so Hertzmes does not show them; read the radio's
screen. What SWR the screen shows into the dummy load has not been noted yet.

The radio ignores PTT from the computer while one of its own tool screens is open (seen
with its SWR scan): it acknowledges the command and stays in receive. Hertzmes notices
this on any radio that reports its own transmit state: if PTT has been on for a second
and a half and the radio still says it is receiving, a red message says nothing is going
out and to look at the radio. Receive audio arrives (very quiet on a
dummy load; nothing was there to decode). The S-meter is shown on Icom's scale, which has
not been compared with the radio's own meter.

## Layout

    hertzmes/rig/      CAT drivers, auto-detect, presets, connection manager
    hertzmes/ui/       touch interface (PySide6)
    hertzmes/audio.py  sound-card engine, spectrum, simulated band
    hertzmes/modem/    keyboard modes (PSK31, RTTY)
    hertzmes/ft8/      FT8/FT4 codec, decoder, contact sequencer
    hertzmes/js8/      JS8 frames, dictionary compression, decoder, station logic (GPLv3)
    hertzmes/winlink/  Winlink message format, B2F protocol, mailbox
    hertzmes/tnc.py    VARA and ARDOP modem links
    hertzmes/simband.py simulated band for the SIMULATOR radio
    hertzmes/secure.py encryption, signing, keystore
    hertzmes/sat.py    SGP4 tracking, passes, Doppler
    hertzmes/rotor.py  rotator drivers
    hertzmes/openrotator.py      Open Rotator: links, status, tools, firmware check
    hertzmes/openrotator_sim.py  pretend Open Rotator controller
    firmware/OpenRotator/         the controller's firmware (Arduino sketch)
    hertzmes/sstv.py   SSTV picture encoder and receiver
    hertzmes/prop.py   propagation forecast (MINIMUF 3.5), sun position, heard stations
    hertzmes/wsjtx.py  listens to WSJT-X's reports (for the GRID page)
    hertzmes/dxcc.py   which country a callsign belongs to (reads cty.dat)
    hertzmes/tracker.py  what the log adds up to, and which stations deserve an alert
    hertzmes/pskreporter.py  who hears me, from PSK Reporter
    hertzmes/spaceweather.py  solar numbers from NOAA
    hertzmes/logbook.py   contact log and ADIF
    hertzmes/logsync.py   uploads to online logbooks
    hertzmes/secretstore.py  API keys and passwords, protected by Windows
    hertzmes/timesync.py  station clock: internet time, GPS, decoded signals

## Rotators

SETUP > ROTATOR chooses the rotator. Yaesu GS-232 (serial) and Hamlib rotctld (network)
behave as before: position is read twice a second, and a satellite pass sends a new target
whenever the bearing has moved 2 degrees.

With ROTOR TRACK on (SAT page) and the satellite still below the horizon, every rotator
type is turned to the bearing where the satellite will rise, elevation 0, five minutes
before the pass begins, so the pass starts with the antenna already there. It is sent once
per pass and announced; the rotator tools stay available until the satellite is up.

**Open Rotator** is the ESP32-based OpenRotator controller. It is one device reachable
four ways, using the same two protocols:

| Link | Protocol | Where |
| --- | --- | --- |
| USB cable | GS-232, 9600 baud | the controller's COM port |
| Bluetooth | GS-232 | the outgoing "Standard Serial over Bluetooth link" COM port, after pairing in Windows |
| WiFi | rotctld | `192.168.4.1:4533`, after joining the controller's own network `Rotator-XXXX` (default password `12345678`) |
| Ethernet cable | rotctld | `169.254.45.33:4533`, one cable straight to the controller |
| Simulated controller | | a pretend controller inside Hertzmes, for trying the screens with no hardware |

Each link keeps its own port or address; the addresses above are filled in and can be
changed. What is different for this rotator:

- Opening the USB or Bluetooth port restarts the controller, so connecting waits two
  seconds and discards its start-up text before the first command.
- During a pass the true bearing is sent every second. Hertzmes does no wrap or flip
  arithmetic: the controller crosses north and unwinds its cable itself.
- The controller stops if it hears nothing for five seconds; the twice-a-second position
  request keeps it going for as long as it is connected.
- The ROTOR page shows the controller's state, fault, battery voltage and unwound cable
  azimuth (asked for every five seconds). A refused target is explained in words: a fault,
  low battery, motors off, or not calibrated. A battery below 10.5 V is announced.
- ROTATOR TOOLS on the ROTOR page: CLEAR FAULT, SET NORTH (with the bearing the antenna
  is pointing at), SET LEVEL, MOTORS OFF / ON. They are disabled while a pass is tracked.
- On connecting, the controller's firmware version is compared with the copy in
  `firmware/OpenRotator/OpenRotator.ino`; if the controller is older you are told where
  that file is so it can be flashed with the Arduino IDE. Nothing is downloaded.

All of this has been tested only against the simulated controller, which was written from
the protocol description, not from the firmware: the firmware file itself has not been
added to `firmware/OpenRotator/` yet, and no real controller has been connected.

## Encryption and the rules

Secured messaging is off in a new installation: there is no SECURE page, nothing is
encrypted or signed, and received protected traffic is shown as it arrives. SETUP >
SECURITY switches it on after a notice has been accepted (amateur rules forbid encryption,
the FCC penalties, and that it is used at the operator's own risk). That choice is
remembered between runs; switching it off again locks the keystore and returns to CLEAR.

Outgoing traffic is CLEAR, SIGNED or ENCRYPTED, chosen on the SECURE page. ENCRYPTED
obscures the meaning of a message; amateur regulations (FCC 97.113 in the US, and
equivalents elsewhere) prohibit that in normal operation. Turning it on shows a warning
that must be confirmed, an ENCRYPTION ON indicator then stays at the top of every screen,
and the program always starts in CLEAR. SIGNED leaves the text readable and adds a tag
proving origin and integrity. Station-identification macros are always sent in clear.

The encryption is standard AES-256-GCM. It has not been independently reviewed or
certified for any government or military use.

## Digital modes: what has been verified

- **FT8** decodes real off-air recordings (two are in `tests/data/ft8`, from the MIT-licensed
  ft8_lib test set) and finds roughly three quarters of what WSJT-X lists for them. It does
  one decoding pass; WSJT-X's extra passes (signal subtraction) are not implemented.
- **FT4** shares FT8's coding and is tested only against its own encoder.
- **PSK31 and RTTY** use the published character tables and are tested only against their
  own modulators.
- FT8/FT4 need the clock within about a second of UTC. The DT column shows how late each
  station appears; if every station shows a similar large DT, pick a better time source in
  SETUP > TIME (see Time below).
- **Winlink** follows wl2k-go (MIT). It is tested against a stand-in server only, never a
  real Winlink gateway. VARA and ARDOP are separate programs that must be installed and
  running; Hertzmes drives them and keys the radio when they ask. Those links are tested
  against stand-ins written from the modems' documented interfaces, not the real modems.
- **JS8** is a port of the protocol from JS8Call. It decodes JS8Call's own test recordings
  (three are in `tests/data/js8`): 25 of the 33 frames JS8Call reports for its nine files,
  including heartbeats, directed commands and dictionary-compressed text. All four speeds
  (SLOW, NORMAL, FAST, TURBO) are received at once. Transmit is tested only against its
  own decoder, not yet against a real JS8Call station. Sensitivity is a few dB short of
  JS8Call's because only one decoding pass is made. Supported: heartbeat, CQ, directed
  commands, free text, group calls, stored-message (MSG) checksums, automatic replies to
  SNR? / GRID? / INFO? / STATUS? / HEARING? (off by default), an inbox for MSG traffic,
  relaying (YOU>THEM), holding mail for other stations (MSG TO:, QUERY MSGS, QUERY MSG n)
  and heartbeat acknowledgements. Those last four follow JS8Call's source and are tested
  between Hertzmes stations only, not yet against JS8Call itself. Nothing is sent
  automatically unless AUTO REPLY is on; acknowledging heartbeats is a further switch in
  the INBOX window and is off by default.
- **JS8 groups** (MY GROUPS in the INBOX window, for example `@NET1 @ARES`): a MSG sent to
  one of your groups lands in the inbox and is acknowledged; questions put to the group
  (SNR?, GRID?, INFO?, STATUS?, HEARING?) are answered as if sent to you. Mail can be held
  for a group (`W1AW MSG TO:@NET1 text`): a member collects it by asking the group
  (`@NET1 QUERY MSGS`, then `W1AW QUERY MSG n`). It stays held for the other members, each
  station is offered it once, and it is offered for 48 hours. **QUERY CALL**
  (`N0ABC QUERY CALL W1AW?`, or to `@ALLCALL` or a group) is answered `YES`, the report
  and how long ago, if that station was heard in the last two hours; otherwise nothing is
  sent. All of this follows JS8Call's source (as every member of a group answers there, a
  group question draws several replies at once) and is tested between Hertzmes stations
  only.

## Logbook

When a contact finishes (FT8/FT4 automatically, or the LOG button in JS8, PSK31 and RTTY) a
popup shows what is about to be logged. Edit anything, then SAVE TO LOG or DISCARD. Nothing
is logged without that confirmation. EDIT on the LOG page reopens a saved contact.

EXPORT writes a standard ADIF file (everything, new since the last export, or today) to
`Documents\Hertzmes`. Every online logbook accepts that file by hand upload. ACCOUNTS holds
the details for direct upload; a service set to AUTO receives each contact as it is saved,
and UPLOAD sends whatever is still waiting. The UPLOADED column shows where each contact
has gone.

| Service | What you enter | Checked against |
| --- | --- | --- |
| QRZ Logbook | Logbook API key (needs a QRZ XML subscription) | a stand-in server only; request format written from memory |
| Club Log | Email, application password, callsign, and an API key that Club Log issues on request | a stand-in server only; request format written from memory |
| eQSL | User name, password, optional QTH nickname | a stand-in server, format taken from eQSL's documentation |
| Wavelog / Cloudlog | Site address, API key, station profile number | a stand-in server, format taken from Wavelog's documentation |
| LoTW | Station location name as set up in TQSL (TQSL must be installed) | a stand-in for TQSL, command line taken from its documentation |

None of these has been tried against the real service yet. Keys and passwords are stored in
`secrets.json`, encrypted by Windows for your user account (DPAPI); they are not readable
on another PC or under another login.

## Time

The station clock is the PC clock plus a correction; Hertzmes never changes the Windows
clock itself. SETUP > TIME chooses where the correction comes from, and the status strip
shows the source next to the time (PC, NTP, GPS, SIG, MAN):

- COMPUTER CLOCK: no correction. Right when Windows is syncing over the internet.
- INTERNET TIME: asks public time servers and takes the middle answer.
- GPS: reads a serial or USB GPS receiver (NMEA). Time is used only once the receiver has
  a fix. Typically within a few tenths of a second, which is enough for FT8 and JS8.
  USE GPS GRID sets the station locator from the same fix.
- DECODED SIGNALS: lines the clock up with the FT8/FT4/JS8 stations being heard. Works
  with no internet and no GPS, as long as the band is open.
- Manual +/- buttons for nudging by ear.

## Propagation

The PROP page answers "which band, and when" for one path: your grid to a target grid
(typed, or tapped on the map).

- Solar flux, A index and K index come from NOAA's Geophysical Alert Message (UPDATE, and
  automatically when the page is opened with numbers more than three hours old). The
  request is a plain download of a public file (set `"prop_auto": false` in
  `settings.json` to stop the automatic one). Offline, SET BY HAND takes the same three
  numbers as WWV reads them out at 18 minutes past the hour (WWVH at 45).
- The map shows daylight and darkness now, the path, and a dot for every station decoded
  in FT8, FT4 or JS8 with a locator in the last hour: real evidence of what is open.
- The grid shows each HF band against each UTC hour of today for the power chosen:
  GOOD (comfortable voice copy), FAIR (readable), WEAK (below what voice needs; narrow
  digital modes may still work) or CLOSED.

The forecast is MINIMUF 3.5 with the path calculation from David Mills's `minimuf`
program, and reproduces that program's published example (see `tests/test_prop.py`). It is
a small empirical model for a median day: its authors quote 3-5 MHz rms error in the MUF,
it assumes simple antennas at both ends, and it knows nothing about storms (watch the K
index), sporadic E, or noise at your location.

LONG, next to the target box, forecasts the same path the other way round the globe and
draws it on the map. That is this program's extension of the model (the same control-point
method, applied 2000 km in from each end of the long arc, with the hops and absorption
worked out along it): MINIMUF and its error figures were published for short paths, so
treat a long-path forecast as a hint of when to listen, no more.

## Grid tracker

The GRID page shows who is being heard, in the manner of GridTracker: a world map divided
into grid squares, with a mark on every square a station has been heard from, coloured by
band, and beside it a roster of those stations, newest first (callsign, square, report,
band, how long ago).

- **Where the stations come from.** Everything Hertzmes decodes itself in FT8, FT4 and
  JS8, and everything WSJT-X decodes while the WSJT-X feed is on (it is to begin with). For
  WSJT-X, leave its Settings > Reporting > UDP Server at the usual 127.0.0.1 port 2237
  and tick "Accept UDP requests" or not as you like: Hertzmes only listens and never
  sends WSJT-X anything. JTDX and MSHV use the same reports. Only one program can listen
  on that port at a time: if GridTracker itself is running, Hertzmes says the port is in
  use and shows the switch off. (To have both, set WSJT-X and both listeners to a group
  address such as 224.0.0.1; the address Hertzmes uses is `wsjtx_addr` in
  `settings.json`.) The WSJT-X FEED switch is under OPTIONS.
- **Stations that did not send a locator.** Most FT8 messages carry a report, not a
  locator. Such a station is placed by the last locator it was heard with, or failing
  that the one in your log. If there has never been one, it is shown on its country: an
  open diamond at the country's reference point, and `~JA` (for Japan) in the roster
  where the square would be. Its distance is then marked "about". A callsign whose
  country cannot be told (or a station at sea) is listed with `----` and left off the map.
- **New squares and countries.** A square that is not in your logbook is outlined
  brightly on the map and its stations are green in the roster; a country that is not in
  your logbook is outlined in amber and listed in amber. Squares you have worked are
  drawn quietly whether or not anyone is there now. The line at the top counts stations,
  squares and new squares. With an empty log, everything is new.
- **Finding your way.** Drag the map to move it, `+` and `-` (or a mouse wheel) to zoom,
  WORLD to see everything. Zoomed in, the squares show their names and callsigns. Tap a
  station in the roster to bring the map to it and read its country, distance, bearing
  and CQ zone; tap a square or a diamond to pick the station there. PATH hands that
  station's locator to the PROP page for a forecast. The boxes at the top limit the
  picture to one band and to the last 15 minutes, hour or 6 hours.
- **Alerts** (OPTIONS; all off to begin with). ALERT: NEW GRID and ALERT: NEW COUNTRY
  put up a message when a station is heard from a square or a country that is not in
  your log, whichever page you are on. The WATCH LIST takes callsigns, starts of
  callsigns, grid squares and grid fields (`3Y0J JA FN42 FN`) and always alerts, in red.
  Everything decoded in one period is gathered into one message, the same news is given
  at most once an hour, and logging the contact ends it. ALERT SOUND adds a beep.
- **AWARDS** adds up the logbook: grid squares, DXCC entities, CQ zones, ITU zones and
  continents, in total and band by band, and which continents and CQ zones are still
  needed. These are contacts *logged*: Hertzmes does not know which have been confirmed
  by LoTW or by card. Zones come from the country, so a country that spans several zones
  (the United States, Canada, Russia, Australia) counts as its one usual zone; the zone
  totals are a guide, not an award application. Worked All States is not counted,
  because nothing on the air says which state a station is in.
- **HEARS ME** (the first box at the top) turns the page round: the stations that
  reported hearing *you*, from PSK Reporter. It is off until PSK REPORTER is switched on
  under OPTIONS, because asking means sending your callsign to pskreporter.info; that
  is all that is sent, at most once every five minutes (PSK Reporter's own request to
  its users), and only while this view is on screen. Hertzmes does not report what it
  hears to PSK Reporter.
- **A contact logged in WSJT-X** is offered for the Hertzmes log as well, in the usual
  check-and-save window; nothing is stored unless you save it. LOG WSJT-X CONTACTS under
  OPTIONS switches that off.

The map is the same outline and day/night shading as the PROP page (no internet needed).
Countries come from `cty.dat`, the country file kept by Jim Reisert AD1C
(country-files.com), bundled unchanged as `hertzmes/cty.dat` (the copy dated 14 November
2026); a newer copy can simply replace it.

What has been checked: the page against stations fed in by the simulator and by a
stand-in for WSJT-X that sends real UDP datagrams built from WSJT-X's published message
format, and against a stand-in for PSK Reporter; one real question to PSK Reporter (about
W1AW) was read correctly. It has not yet been run beside a real WSJT-X. Still not there,
compared with GridTracker: confirmations (LoTW), Worked All States, reporting your own
decodes to PSK Reporter, and its chat.

## SSTV

DIGI > SSTV sends and receives pictures in Robot 36, Martin M1/M2 and Scottie S1/S2.
Reception starts by itself on the mode header and saves each finished picture to
`Documents\Hertzmes\sstv`; START RX NOW joins a transmission already under way.

To send, LOAD PICTURE takes any image file. It is resampled to exactly what the chosen mode
carries (320x240 or 320x256), which is all an analogue SSTV mode can send: a larger file
would not add detail and there is no smaller size to choose. Air time is set by the mode
alone: Robot 36 takes 37 s, Martin M2 59 s, Scottie S2 72 s, Scottie S1 111 s, Martin M1
115 s. CALLSIGN ON PICTURE draws your callsign across the top. FILL FRAME crops to fill the
picture; WHOLE PICTURE keeps everything and adds black bars.

The receiver decodes pictures made by PySSTV, an unrelated encoder (one is in
`tests/data/sstv`), and copes with mistuning and sound-card clock error. It has not yet
been tried on off-air recordings or against MMSSTV.

## Licence

Hertzmes is distributed under the GNU General Public License version 3 (see `LICENSE`),
because the JS8 support in `hertzmes/js8` is derived from JS8Call, which is GPLv3. If you
give the program to anyone, you must make the source available to them under the same
licence. Other third-party material: FT8/FT4 tables and test recordings from ft8_lib
(MIT), Winlink protocol code ported from wl2k-go (MIT), the propagation model ported from
David L. Mills's minimuf 3.5 (permissive licence, reproduced in `hertzmes/prop.py`), the
map outline from Natural Earth (public domain), and the country file `cty.dat` by Jim
Reisert AD1C (country-files.com), included unchanged as it is with WSJT-X and most
logging programs.

## Audio

Each radio preset names the sound devices that carry its receive and transmit audio
(SETUP > RADIOS). Audio runs only while the DIGI page is open. With the SIMULATOR preset
the page shows a built-in band and loops your own transmissions back onto the waterfall.
In SSTV a simulated station sends a Robot 36 picture, then a Martin M2 one, and repeats.
In JS8, W9XYZ now and then sends you a MSG, which lands in the INBOX.
In FT8/FT4 the simulated stations keep real UTC timing: K1ABC calls CQ and completes a
contact when answered, and W9XYZ answers your CQ.
