# UI checks

Scripts that drive the real Hertzmes interface with the built-in simulator and
assert on what happens. They are not collected by pytest because they run in real
time (the FT8 one takes about four minutes) and one of them shows a window.

    .venv\Scripts\python.exe devtools\ui_checks\01_core_screens.py

Each prints `OK` at the end, or a traceback at the first failed check, and writes
screenshots to a temp folder it names on its first line. All of them use a scratch
data folder, never your real Hertzmes settings.

- All but `03` run with a hidden window. `06_js8.py` takes about six minutes.
- `03_onscreen_keyboard.py` must show the real window for a few seconds, because
  keyboard focus only behaves properly on a visible, active window. Do not type
  while it runs.
- Run them one at a time: the simulator keeps real time and two runs starve each other.
- `05_winlink_mail.py` talks only to stand-in servers on 127.0.0.1.
- `07_logbook.py` uploads only to stand-in services on 127.0.0.1.
- `08_time_sync.py` makes one real query to public internet time servers (it carries on
  if there is no connection).
- `09_sstv.py` receives a picture from the simulated station and sends one; about 90 s.
- `10_secure_toggle.py` checks that secured messaging is off until the notice is accepted.
- `11_propagation.py` uses a stand-in for NOAA, then makes one real request to NOAA (it
  carries on if there is no connection); about a minute. Includes the long path.
- `12_js8_inbox.py` hands frames straight to the JS8 screen, so it needs no audio and
  takes a few seconds. Includes groups and QUERY CALL.
- `13_open_rotator.py` drives the Open Rotator screens against the simulated controller,
  including turning to the rise bearing before a pass; about a minute.

- `14_grid_tracker.py` drives the GRID page: stations from the program's own log of what
  was heard and from a stand-in WSJT-X sending real UDP datagrams to a spare port on
  127.0.0.1 (never the real port 2237), countries, alerts, the awards and options
  windows, a contact logged in WSJT-X, and a stand-in PSK Reporter on 127.0.0.1 (never
  the real site); about fifteen seconds.

- `15_split.py` puts the simulated radio in split: the transmit frequency in the status
  strip, SPLIT OFF on the RIG page, the message when a digital transmission starts in
  split; about ten seconds.

- `16_hamqth.py` drives the HamQTH account, LOOK UP, the self-filling check-and-save
  window, the upload after SAVE, a corrected contact, and tapping stations on the FT8, JS8
  and GRID screens, all against the stand-in in `tests/hamqth_server.py` on 127.0.0.1
  (never hamqth.com); about fifteen seconds.

- `17_lotw.py` drives the LoTW account, the user list, confirmations (by the button and
  by the daily check), the QSL mark, the confirmed award counts and "uses LoTW" on three
  screens, against the stand-in in `tests/lotw_server.py` on 127.0.0.1 (never
  lotw.arrl.org); about fifteen seconds.

- `18_nicknames.py` drives nicknames: the NICKNAMES window on the LOG page, a nickname
  given from a station card with no callbook account, and nicknames shown or typed on the
  LOG, FT8, JS8, GRID and MSG screens. It talks to no server; about fifteen seconds.

- `19_gateway.py` drives the mail gateway: SETUP > GATEWAY, a message sent from the MSG
  page through the gateway in the same program and its answer collected again, and e-mail
  by JS8 at both ends (the INBOX window's E-MAIL and GET MAIL). The mail account is the
  pair of stand-ins in `tests/mail_server.py` on 127.0.0.1 (never a real provider), and
  the gateway listens on a spare port; about fifteen seconds.

- `38_direct_mail.py` drives direct mail on the MSG page against a second station (the
  program's own direct-mail code in a folder of its own) on 127.0.0.1: the DIRECT links
  and their separate mailbox, a first contact that exchanges the keys, mail both ways, the
  KEYS window (fingerprints, CHECKED, ANSWERING), the other station calling in and proving
  its key, a message sealed with ENCRYPT once secured messaging is on, and a sealed message
  shown as it came when that is off; a few seconds.

- `51_fox_collaborate.py` drives COLLABORATE on the FOX page: a hunter's report typed in (a compass bearing,
  the place in degrees and minutes, the mistakes refused), another whose place is tapped on the map, the
  picture itself looked at pixel by pixel (shaded inside one cone, untouched where all three overlap),
  CHANGE, DELETE, the night colours, NEW HUNT. A few seconds.

- `50_radio_library.py` drives SETUP > RADIOS: FIND RADIO over the whole library, ADVANCED (serial framing,
  lines held on, Hamlib), a radio only Hamlib knows connected through a rigctld the program starts (a
  stand-in, `tests/fake_rigctld.py`, on a port that does not exist), and favorites: refused before a radio
  has connected, then first and starred in SETUP's lists and on the RIG page, and kept. About 20 seconds.

- `49_rotator_v2.py` connects to the pretend V2 rotator controller (GPS, heading sensor, battery monitor)
  and looks at the STATUS tab, the telemetry line on the ROTOR page, the station position and clock taken
  from the rotator's GPS, true north from the heading, colours on the SETTINGS tab, the sensor scan, and
  that this board is only offered its own firmware. Nothing is opened; about 25 seconds.

- `48_radio_to_radio.py` drives mail radio to radio by the built-in packet link: N0ABC (the real UI, the
  simulated radio) and W1AW (the program's own code in a folder of its own), every frame through the modem
  sound both ways. N0ABC calls and a filled-in form goes out with its data file; then N0ABC answers in the
  background on another page and W1AW calls in. At the real speed of 1200 baud: about a minute. Run it by
  itself.

- `47_forms.py` drives the FORMS and CREATE FORM tabs of the MSG page: a form made line by line, tried, saved,
  filled in and put in the outbox with its data file; a web-page form "filled in" by a stand-in for the
  browser; a received form shown and answered with its reply form; edit, hide, show again, delete, add from
  a file; every theme at 853 x 533. It uses a made-up tree of standard forms in the scratch data folder. About
  15 seconds.

- `46_map_aprs.py` drives this station's own APRS on the MAP page: SEND POSITION (refused until the radio
  is on the APRS frequency in FM), MY APRS, a spot tapped on the map, the BEACON, messages, an object put on
  the map and removed, and the internet feed against `tests/aprsis_server.py`. Every packet is decoded
  again from the sound that went to the simulated radio. About 40 seconds.

- `45_repeater_directory.py` drives the REPEATERS page's offline directory: the REPEATERBOOK button (no
  browser is opened), importing made-up lists in RepeaterBook's field names and CHIRP's layout, searching,
  KEEP IN MY LIST, EMPTY IT. A few seconds.

- `44_fox_steps.py` drives the FOX page's numbered steps: the frequency window, WHERE AM I, the hand-held
  window with its bar and tone (a stand-in: no sound device is opened). A few seconds. `35` still covers
  the rotator sweep and the fix.

- `43_scan_freeze_step.py` drives the SCAN page with an ordinary radio (LIVE, STEP across 100 kHz, which
  takes two passes of about 25 s) and the freezing: LISTEN off, a tap that plays a transmission again from
  what was kept, CLIPS and EXPORT, with the stand-in HackRF. About two minutes; run it by itself.

- `42_rig_waterfall.py` drives the RIG page's waterfall: the simulated radio's band on its real
  frequencies, tap to tune, the wheel, wider and narrower, lower sideband, FM, the sound handed between the
  RIG and DIGI pages, then the stand-in HackRF. About 40 seconds.

- `41_themes_log_sat.py` drives every theme on every main page (the window must stay 853 x 533), the maps
  zooming where the pointer is and on a double tap, your own alert sounds, the radio's row on the LOG page
  and the radio's own frequencies on the SAT page. About 40 seconds.

- `40_sound_guard.py` drives Windows' default speaker and microphone being kept off the
  radio: the computer's own devices remembered, the default put back, the window that asks,
  the pickers and the switch in SETUP > STATION, and a radio's sound devices filled in by
  AUTO-DETECT. Windows, the sound devices, the interface and the ports are stand-ins: nothing
  on the computer is read or changed; a few seconds.

- `39_digirig_lite.py` drives a handheld on a sound interface that keys by its own chip (a
  Digirig Lite): what SETUP > RADIOS offers for it, AUTO-DETECT finding it, the RIG page's
  PTT moving the interface's pin, never left keyed on disconnect. The interface, sound
  devices and serial ports are stand-ins; a few seconds.

- `20_satellite_radio.py` drives satellite radio work on the SAT page: the transponder
  window, Doppler to the simulated radio (receive and transmit), dial prompts and the pass
  plan for a radio tuned by hand, LISTEN / TALK and the RIG page's VOICE, and the SETUP
  form for a radio with no CAT. The keying line and the sound devices are stand-ins, and
  the page's clock is moved into a pass; about half a minute.

- `21_sdr_receiver.py` drives the SDR receiver: SETUP > SDR and its TEST, a TH-9800 preset
  that receives through the SDR (its bands on the RIG page, VOICE, the DIGI page's
  waterfall), a satellite pass where the SDR follows the downlink, and what is said when
  rtl_tcp is not there. rtl_tcp is the stand-in in `tests/rtl_server.py` on a spare port
  of 127.0.0.1 (never the real port 1234); about forty seconds.

- `22_scan.py` drives the SCAN page with an SDR receiver as the only radio: the live wide
  waterfall, the signals found and their names, choosing one and listening, the listening
  modes, a band sweep, going from a sweep to the exact frequency, and the refusals to
  transmit. The HackRF is the stand-in program `tests/fake_hackrf.py` (the receiver's
  `_make` and the page's `_program` are pointed at it before anything runs); under a minute.

- `23_scan_keep.py` drives what the SCAN page keeps: bookmarks, the record of signals
  heard, a recording and its playback in place of the receiver, the bookmark scanner, the
  list of decoded text, and deleting each. Stand-in HackRF; under a minute.

- `24_direction.py` drives FIND DIRECTION on the ROTOR page with the simulated rotator and
  the stand-in HackRF, with a pretended antenna pattern laid over what the receiver reads;
  about a minute.

- `25_decoders.py` plays recordings holding an APRS packet and a weather-radio alert in
  place of the receiver and expects the text under MESSAGES DECODED (and the alert's
  banner), then fills the AIRCRAFT view from a stand-in for a HackRF on 1090 MHz; half a
  minute.

- `26_packet.py`: packet work on the MAP page (it was DIGI > PKT until 2026-12-20): no PKT button
  on DIGI, PACKET TOOLS and PACKETS HEARD in MY APRS, every packet in the radio's sound listed, and
  a position at 9600 baud sent by the fast path and decoded again from what went out.

- `27_map.py` drives the MAP page (APRS, ships, LISTEN 1090 with a stand-in source), the
  MORE page's tiles, GRID FROM GPS and the Morse switch; about fifteen seconds.

- `28_auto_pass.py` drives AUTO on the SAT page with the stand-in HackRF and the page's
  clock moved through a pass, for SO-50 and for a pretend Meteor satellite (whose
  recording goes to the picture decoder); about twenty seconds.

- `29_calibrate.py` drives CALIBRATE with a pretended receiver 4 ppm out, counting the
  correction one way and then the other; about twenty seconds.

- `30_cw.py` drives DIGI > CW with the simulated radio: decoding the simulated station,
  taking its callsign, a phrase and free text sent (and decoded back from what went out),
  the contact logged through the check-and-save window, HEAR on a stand-in speaker; about
  a minute and a half (the simulated band repeats every 33 seconds).

- `31_radio_notes.py` drives the notes for each radio: SETUP > RADIOS, NOTES on the RIG
  page, the reminder once per connection on the DIGI page; half a minute.

- `32_pictures_and_my_sats.py` drives MORE > PICTURES (made-up fax, Meteor and SSTV
  pictures in scratch folders) and MY FREQUENCIES in the SAT page's transponder window;
  about ten seconds.

- `27_map.py` also checks the street map itself since 2026-11-23: its colours at a known
  place (land, a freeway, water, a town's area), the zoom buttons, dragging, DARK, the
  night theme and HOME. `09_sstv.py` also checks AUTO TUNE and the FREQUENCIES window.

- `33_tmv71.py` drives the Kenwood TM-V71A against the pretend radio (a preset whose port
  is `SIM` connects to `hertzmes/rig/tmv71_sim.py`): the panel on the RIG page, keying
  refused out of band, a pass on both bands from the SAT page, the pass watchdog, the
  callsign reminder, the event log; about forty seconds, real time (run it alone).

- `34_band_plan.py` drives the BAND PLAN box on the LOG page and LICENSE CLASS in SETUP >
  STATION: what a General, a Technician and nobody in particular are shown; ten seconds.

- `35_fox_hunt.py` drives MORE > FOX with the simulated rotator and a stand-in HackRF: two
  sweeps from two places (set with MY SPOT and a tap on the map), the crossing and its
  distance, a bearing by hand, DELETE and NEW HUNT; about a minute and a half, real time
  (run it alone).

- `36_station_tools.py` drives the packet TOOLS window (digipeater, the space station's
  set-up), SET TRUE NORTH after a direction sweep, POINT ANTENNA on the map (a station, then
  a balloon) and MORE > REPEATERS (found with a stand-in HackRF, saved as a file, written to
  the pretend TM-V71A); about two minutes, real time (run it alone).

- `37_signals.py` drives MORE > SIGNALS with a stand-in for the internet: fetching the
  database, matching by frequency, width, the SCAN page's choice and words; ten seconds.

Since 2026-11-23 the window really is 853x533 in these checks (it used to come up wider
than asked, because sizes were worked out before the theme was applied). A check that
passes only at a wider window is a real finding about the 7-inch screen.

A modal window that nobody answers hangs a check for ever: give each run a time limit and
stop only that check's own process.

A check that fills in an account must have the stand-in's address stored in the settings
before it presses any button: `16` once sent a made-up login to the real hamqth.com.

A check that looks at the SETUP form for a radio with no CAT must put a stand-in in
`cm108.backend` first (`20` and `39` do): otherwise a Digirig Lite left plugged in changes
what the form offers. pytest does this for every test (`tests/conftest.py`). In the same way a
check that presses the sound pickers in SETUP > STATION must first put a stand-in in
`winsound.backend`, or it changes Windows' real default device. End a check by printing OK and
falling off the end, and look at its exit code: `os._exit` crashed on the way out in `39`.

No screen check touches a real radio. Checks of a connected radio are done by hand with
`devtools/cat_check.py` (never keys).
- `33_rotator_setup_tools.py` drives ROTATOR TOOLS (jog, measure, flips, settings, the SENSORS
  read-out, network, an update over the link) against a simulated rotator that is built
  wrong on purpose, and the firmware loader against a stand-in board. No serial port is
  opened; about 45 seconds.

Since December 2026 the RIG and MAP pages run the radio's sound (and the RIG page an SDR receiver) while
they are showing. A check that wants to see the sound or the receiver let go has to leave for a page that
uses neither (LOG, say), not for the RIG page. A check that plays sound through `Ctx.play_sound` or
`Ctx.play_alert` must put a stand-in in `alertsound.player` first, and one that opens the FOX page's
hand-held window one in `foxtone.opener`; pytest does the first for every test (`tests/conftest.py`).
A check that switches the APRS internet feed on must store the stand-in server's address in
`aprsis_addr` BEFORE anything else, or it reaches for the real APRS servers.

A check that opens a form must put a stand-in in `forms_ui.opener` first, or the computer's web browser is
started; `47` shows one that fetches the page and posts the fields as a browser would. Forms are looked for
in the scratch data folder (`forms\Standard_Forms`) before the real folder beside the program, so a check
that makes its own tree there never reads the real one.

Checks of 8 and 9 December 2026 (each about half a minute unless said; all use stand-ins for the internet):
- `52_wspr.py`: WSPR spots on the map, LINES, filters, a slot decoded with the real decoder, the beacon.
- `53_contest.py`: a general contest and a POTA activation logged, duplicates, exports, a Morse message.
- `54_adif_import.py`: a made-up ADIF file through the LOG page; nothing left pending for upload.
- `55_backup.py`: back up, restore into an empty data folder, the second start shows the data (each start a process of its own).
- `56_spots.py`: the DX cluster against `tests/cluster_server.py`, filters, TUNE, LOG IT, labels on the RIG waterfall.
- `57_ale.py`: sounding, a station heard, a call answered and linked, a text (about two minutes; it loads only the ALE page).
- `58_fox_on_air.py`: SEND MINE decoded back, a report taken in as a pin and cone, SPEAK with a stand-in voice.
- `59_terrain.py`: GET TERRAIN from a stand-in, a profile, coverage tint, delete.
- `60_streets.py`: counties from a stand-in, streets and a name drawn on the MAP page.
- `61_moon_sun.py`: MOON and SUN in the SAT list with no elements, the rotator following.
- `62_knob_pedal.py`: keys learned, tuning, the pedal keying and let go when the window is deactivated.
- `63_comm_plan.py`, `64_net_control.py`: the PLAN page with an injected clock; a net run and its ICS-309 files.
- `65_everything_together.py`: every page with the simulated radio (window size, no red banners, sound held and let go, every
  theme, transmissions across page changes, the radio taken away), then the same with a pretend QMX (the CAT emulator from
  the tests, the simulated band for its sound): WSPR bands in its DIGI mode, keyed by TX / RX, its keyer, split, a radio
  falling silent. About two minutes. Run this one before a session with a real radio.
- `66_digi_tune.py`: the DIGI page's tuning window (the selected mode's button tapped again): bands and frequencies, the
  radio's band marked, a band tunes the radio, Morse allows for its tone, no window for SSTV and packet, no radio.
  A check that taps a mode button while that mode is already showing will now hang on this window: use `dp.set_mode()`.
- `68_contacts.py`: MORE > CONTACTS: add, change, delete, groups made / renamed / deleted, a new group typed in the
  contact window, search and the group filter, the chooser, TEXT A PHONE to one contact and to a group, CONTACTS in
  a new mail message, names carried over from the old `aprs_phones` setting. Made-up numbers and addresses only.
- `69_update_prompt.py`: the window for a newer version (against a stand-in for GitHub; the installer is never run):
  REMIND ME TOMORROW / IN A WEEK, not during a transmission, a file with the wrong checksum refused, INSTALL NOW
  fetches, starts the installer and closes the program, a copy run from the project folder is only told.
- `70_gpsd.py`: SETUP > TIME with the gpsd GPS source (a pretend gpsd on a local socket): the GPS SOURCE box and
  the address fit 853x533, gpsd used with no serial port chosen, fix and satellites shown, a gpsd that hangs up
  means no position, AUTOMATIC takes a gpsd that answers.
A failed assertion in these ends with exit code 139 (a crash on the way out), not 1: any code but 0 is a failure.
