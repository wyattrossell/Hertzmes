# Hertzmes

<p align="center"><img src="hertzmes/art/splash_04.jpg" alt="Hertzmes ham radio" width="294"></p>

One touch-first program for running an amateur radio station: rig control, digital
modes, pictures, mail, logging, propagation, satellite tracking, rotator control and
message protection. Built for small rugged tablets such as the
Panasonic FZ-M1 (7", 1280x800).

## Install

Ready-made installers are on the project's GitHub page under Releases
(github.com/wyattrossell/Hertzmes/releases). Each holds everything, its own Python
included, so the computer it goes on needs no internet connection:

- **Windows**: run `Hertzmes-<version>-Setup.exe` (or unzip the `windows-x64` zip and
  run `Install.cmd`). It installs for your user only, with an icon on the desktop and
  in the Start menu. Windows may warn that the publisher is unknown: the file is not
  signed. Remove it under Settings > Apps.
- **Linux** (x86_64): unpack the `.tar.gz` and run `./install.sh`. It needs a few
  system libraries that are not in the package (PortAudio and the X11 pieces Qt uses);
  the installer names them if one is missing, and `setup/README.md` lists them. Fetch
  those while the computer still has a connection.
- **Mac**: unpack the `.tar.gz` for your Mac (`arm64` for Apple silicon, `x86_64` for
  Intel) and open `Install Hertzmes.command` (the first time: right-click > Open).

Hertzmes is written and tested on Windows. The Linux package was installed and
started on Ubuntu 24.04; radios, sound and rotators have not been tried there. The Mac packages have never
been run on a Mac.

At every start, when there is a connection, the program asks GitHub whether a newer
version has been published. The question names the program and its version and nothing
else. When there is a newer one a window says so and asks: INSTALL NOW, REMIND ME
TOMORROW or REMIND ME IN A WEEK (shut without choosing, it asks again at the next
start). It never appears during a transmission. INSTALL NOW fetches the installer for
this computer from the release on GitHub, checks its size and checksum, and on Windows
starts Setup and closes Hertzmes while it installs (Setup offers to start it again);
on Linux and on a Mac it says where the package is and how to run its installer. Your
log, settings and keys are not touched. Nothing is fetched or installed without that
button. A copy run from its project folder is only told. Setting `update_check`
switches the whole thing off.

The installers are made by `devtools/build_setup.py` into the `setup/` folder (see
`setup/README.md`).

## Run from this folder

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

Also in this folder, and not part of the program: the Open Rotator's hardware files
(`OpenRotator-printed-parts-v0.2/` with the 3D-print files, the connection lists, the
v2 board's Gerber files, `Component photos/`, `rotator_wiring.svg`) and
`GOES-helix-antenna-v0.1/` (an antenna design).

## What works now

The buttons down the left side are the pages used all the time: RIG, DIGI, ALE, APRS (the
map page), MSG, LOG and SAT. MORE opens the rest (SCAN, PROP, GRID, ROTOR, SETUP, and SECURE
when it is switched on). That keeps every button on the side finger-sized on a 7-inch screen:
at 853x533 they are 50 pixels high.

| Module | Status |
| --- | --- |
| RIG | Frequency, band, mode, S-meter, PTT (CAT / RTS / DTR), TX watchdog |
| SETUP | Radio presets, serial auto-detect, station details, themes, touch dead-border, time source |
| LOG | Confirm-and-edit popup after each contact, filled in from the HamQTH callbook; callsign lookup; ADIF export; upload to HamQTH, QRZ, Club Log, eQSL, Wavelog/Cloudlog and LoTW |
| SAT | Pass prediction, live az/el, rotor tracking (the antenna is turned to the rise bearing five minutes before a pass); each satellite's transponders with uplink, downlink and tone; Doppler correction of both, sent to a radio with CAT or given as dial prompts and a pass plan for a radio tuned by hand; LISTEN and TALK through the computer |
| ROTOR | Yaesu GS-232A/B, Hamlib rotctld, Open Rotator (USB, Bluetooth, WiFi, Ethernet), tap-the-compass pointing |
| DIGI | Waterfall; FT8 and FT4 with automatic contact sequencing and logging; JS8 (JS8Call-compatible) messaging with inbox, relay, stored mail and groups; PSK31 and RTTY keyboard modes; SSTV pictures (including PD120). Packet and APRS are on the APRS button (the map page) |
| SCAN | For an SDR receiver (HackRF, RTL-SDR) used by itself, receive only: a wide live waterfall, a HackRF swept across whole bands, the signals found listed and named from a frequency guide built into the program (no internet), tap to tune, listen in narrow FM, AM, broadcast FM, USB or LSB |
| MSG | Winlink mail: inbox/outbox/sent, compose, send-receive over internet (telnet) or a VARA / ARDOP modem |
| GATEWAY | SETUP > GATEWAY: this station as your own bridge between radio and ordinary e-mail, through your own mail account; answers over the internet, a VARA / ARDOP modem, or JS8 |
| SECURE | Off until enabled in SETUP > SECURITY. AES-256-GCM encryption, readable signed messages, passphrase-protected keystore |
| Keyboard | Built-in on-screen keyboard, switched with the KBD button |
| PROP | Solar flux, A and K from NOAA or entered by hand; day/night map; band-by-hour forecast for a path, short way or long way round; stations heard |
| GRID | Every station heard, on a world map of grid squares, with a roster: from Hertzmes's own FT8, FT4 and JS8 decoding and from WSJT-X; new squares and countries marked, alerts and a watch list, award counts from the log, who hears you (PSK Reporter), contacts logged in WSJT-X offered for this log |

## Added in December 2026

None of what follows has met a real radio, receiver, rotator or signal yet: it was built and checked
against the simulated radio and stand-ins. Each part says what it needs.

**A waterfall on the RIG page.** The frequency display is smaller and shares its room with a
waterfall drawn against the real frequency. Tap or click a signal and the radio tunes to it; the mouse
wheel over the waterfall is the fine tuning (10 Hz a notch in SSB and CW, 2.5 kHz in FM, 100 Hz in
AM); `+` and `-` beside it make the stretch in view narrower or wider. What it can show depends on
the radio:
- An SDR receiver shows a wide piece of the band at once: up to 240 kHz with an RTL-SDR, 2.4 MHz
  with a HackRF.
- A radio heard through a sound card (QMX, X6100, FT-891) delivers only what its filter passes, about
  3 kHz. In SSB and CW that is drawn where it really is on the band. Made wider than 3 kHz, the view
  shows where the radio has been tuned so far, and nothing where it has not: tuning across the band
  paints the picture.
- In FM and AM a sound-card radio's sound is speech, not a piece of the band, so the picture then shows
  the pitch of the sound and a tap cannot tune (the wheel still does).
In Morse, FM and AM a tap lands on the middle of the signal tapped; in SSB it goes exactly where you
tapped, because the right place is the edge of the speech, which only you can judge. The CW picture
assumes the radio's sidetone is 700 Hz (setting `cw_pitch`).

**SCAN with an ordinary radio.** The SCAN page no longer needs an SDR. With a radio heard through a
sound card, LIVE shows the 3 kHz it hears, and three new views, STEP THE RADIO (100 kHz around it,
500 kHz around it, the whole band it is on), tune the radio itself across the stretch a step at a
time and put the pieces side by side. 100 kHz takes about 25 seconds a pass; the radio cannot be
listened to meanwhile; choosing a signal stops the stepping and tunes to it; STOP puts the radio back
where it was; it stops by itself if the radio transmits. An SSB radio is stepped by its sound (in upper
sideband), an FM radio channel by channel by its signal meter, or by its squelch where that is all it
reports (the TM-V71A). A radio tuned by hand cannot be stepped.

**SCAN: freeze, and hear it again.** Switching LISTEN off (or STOP) in the LIVE view freezes the
waterfall, and with it the last half minute of everything the receiver delivered, which is kept in
memory all the time for this. Tap a transmission in the frozen picture: where you tap says which
frequency, how far down says how long ago, and up to 20 seconds from that moment are played on the
computer's speaker in the listening mode chosen. Another mode button and another tap plays the same
moment that way. Each stretch played is kept as a WAV file: CLIPS (HEARD AGAIN) in the list holds
the ten newest, the oldest making way; EXPORT there copies one to `Documents\Hertzmes\clips`, where
nothing overwrites it. With a HackRF everything in the picture can be played again (the half minute
takes about 150 MB of memory while the page is open); with an RTL-SDR it is the 240 kHz round the
tuned frequency; with a sound-card radio it is the sound as the radio heard it. A swept or stepped
picture keeps no sound. START or LISTEN goes on.

**The radio on the LOG page.** A row above the entry row shows what the RIG page shows: the radio,
its frequency, band, mode, signal meter, and whether it is receiving, transmitting or in split.

**SAT: is the radio where the satellite needs it?** Under RECEIVE ON and TRANSMIT ON the page shows
where the radio itself says it is. A pair that agrees turns the theme's "good" colour (green in most
themes, blue in the color-blind ones) and the caption says MATCH; one that does not turns the transmit
colour and the caption says how far off and which way. A radio that cannot report its frequency (one
tuned by hand, or none connected) shows RADIO FREQ UNKNOWN in that colour.

**Your own APRS on the MAP page.** Through the mobile or handheld connected on the RIG page:
- SEND POSITION sends where you are once; BEACON keeps sending it. With a GPS receiver the beacon
  paces itself by speed and turns (often when fast or turning, every half hour when parked); without
  one it goes by the clock (2, 5, 10 or 30 minutes). It is off at every start and stops when you leave
  the page.
- Where you are: the GPS receiver if it has a fix; otherwise a spot you tap on the map (MY APRS > MY
  SPOT); otherwise the middle of your grid square. A beacon cannot find out where you are: it sends the
  place it is given.
- Nothing goes out unless the radio is in FM on the APRS frequency (144.390 MHz; 144.800 in Europe):
  MY APRS > TUNE THE RADIO puts it there. A radio tuned by hand is trusted to be there.
- MY APRS also sets what follows your callsign (-9 a car, -7 a handheld), your symbol, the words sent
  with your position, and the path.
- MESSAGES sends an APRS message to the station chosen on the map and lists what came in and what went
  out, marked when the other station says it has it. Until then it is sent again by itself: after
  30 seconds, then 1, 2 and 4 minutes, each time waiting until nobody is heard sending a packet, and
  only while the MAP page is showing; after five tries it is marked as unanswered. A message for you
  raises a banner and a sound
  whatever page is showing. A callsign with another suffix is another station: KN4VFF-3 on a telephone
  and KN4VFF here can write to each other.
- AUTO ACK (in MY APRS, off until you switch it on) answers each numbered message for you with the
  acknowledgement its sender waits for. The answer is a transmission and goes out by radio while the MAP
  page is showing and the radio is on the APRS frequency, also for a message that came by the internet
  feed; the sender sees it when a station or gateway hears it. A message sent again is answered again.
- TEXT A PHONE (in MESSAGES) sends a text to a mobile telephone through the APRS text gateway, the
  station `SMS` (aprs.wiki, run by NA7Q). Type the number any way you like, or a name you gave it
  before: the window puts it in the gateway's form, counts the letters that fit (55 for a ten-digit
  number), swaps what a packet cannot carry and shows exactly what will go out. The telephone's
  number has to be signed up at aprs.wiki first. An answer comes back from `SMS` and is listed as
  TEXT FROM that number or name; the telephone writes it as `@YOURCALL words` (with the suffix you
  send under). REPLY on it opens the window again; GET TEXTS I MISSED asks the gateway for what came
  while you were off the air. Switch AUTO ACK on, or the gateway sends each answer three times.
  Everything goes in clear, an internet gateway has to hear you, and it is not for emergencies.
  Names for numbers stay on this computer.
- PUT AN OBJECT ON THE MAP (in MY APRS), then a tap, sends a named marker (CHECKPT 1, AID STN) to every
  APRS map at an event; it is sent again every ten minutes while BEACON is on; choose it and REMOVE
  OBJECT takes it off everyone's map.
- Stations are drawn as what their symbol says (car, house, person, digipeater, weather station, boat,
  aircraft, balloon); the symbol table is from memory and the everyday ones are the safe ones.
- INTERNET FEED (off until you switch it on) also shows stations from the APRS internet network round
  your place. It logs in with your callsign and asks for stations round your position rounded to about
  ten kilometres; it only receives.
While the MAP page is open the radio's sound runs, so other stations' packets are decoded here: this page is where all packet work is done.

**FOX page in numbered steps.** 1 THE FOX'S FREQUENCY: type it, or pick a saved one, a SCAN bookmark,
or something SCAN found in the last two hours; the receiver is put on it (FM, or Morse below 30 MHz).
2 WHERE AM I, then a tap on the map (or the GPS receiver). 3 a bearing: SWEEP with the rotator, or
HAND-HELD for an antenna in your hand: a big signal bar and a tone that rises with the signal while you
swing it, a mark where it was strongest, then type the compass bearing; TYPE ONE IN is for a bearing
reported by someone else. 4 the same from somewhere else. The step to do next is outlined and a finished
one is ticked. The frequencies offered at first (146.565 MHz for 2 m hunts in the United States,
3.579545 MHz for 80 m) are from memory.

**Maps zoom where you point.** On the GRID map and on the street map (MAP, FOX) the mouse wheel zooms on
the place under the pointer, and a double tap or double click zooms in on the place tapped.

**Your own alert sounds.** SETUP > STATION > ALERT SOUNDS (also GRID > OPTIONS > CHOOSE SOUNDS): a WAV
file each for NEW GRID, NEW COUNTRY, WATCH LIST and MESSAGE FOR YOU. Hertzmes keeps its own copy and
plays it on this computer's speaker, never through a radio; at most 8 seconds are played. Only WAV is
read: MP3 has to be saved as WAV first.

**Repeaters you can look up offline.** REPEATERBOOK opens repeaterbook.com in your browser. Their rules
do not let a program fetch or carry their list, but any registered user may export lists for their own
use: sign in there, search your area, EXPORT (CSV or CHIRP), then IMPORT A FILE here. The DIRECTORY view
then finds repeaters by callsign, town, frequency or band, the nearest first, with no internet. KEEP IN
MY LIST copies one to the list that WRITE TO THE RADIO and SAVE AS A FILE work from. No real RepeaterBook
export has been read yet: columns are matched by their headings, and the first real file is the test.
Data courtesy of RepeaterBook.com; an export is for your own use and not to be passed on.

**Thirteen themes.** SETUP > STATION > DISPLAY THEME: TACTICAL, NIGHT (RED), DAY (SUNLIGHT), PAPER (SOFT
DAY), ARCTIC (COOL DAY), BLUE, SLATE, NEON SUNSET, RETRO (GREEN SCREEN), VINTAGE RADIO, HIGH CONTRAST,
and COLOR-BLIND SAFE in a dark and a day version. PAPER and ARCTIC are light without the glare of DAY.
In the color-blind themes "good" is blue and "transmitting" is orange, never green against red, and
the waterfall runs from dark blue to yellow. Every theme is tested for readable contrast.

**Found on the way.** With audio running, the DIGI page was 877 pixels wide, more than a 7-inch screen
has; its level read-out now sits in the bottom line.

## Radios

Native drivers: Icom CI-V, Yaesu "new CAT" (FT-991A/891/710, FTDX series), Yaesu
FT-817/818/857/897, Kenwood, Elecraft, QRP Labs QMX/QDX, Xiegu X6100, Kenwood TM-V71A /
TM-D710. Anything else works through Hamlib `rigctld`, which Hertzmes starts by itself for a
radio chosen from the list (see the radio library below). `devtools/cat_check.py` checks CAT on a
connected radio without ever keying it.
The built-in SIMULATOR preset exercises every screen with no radio attached.

**The radio library.** SETUP > RADIOS lists 379 radios from 83 makers, the way WSJT-X and
JS8Call do. There are three kinds, and the form says which a radio is when you choose it:

- **134 radios Hertzmes speaks to itself**: Icom (CI-V), Yaesu (the newer CAT and the
  FT-817 family's), Kenwood, Elecraft, QRP Labs, Xiegu, and radios and programs that copy
  Kenwood's commands (FlexRadio's SmartSDR CAT, Thetis, ExpertSDR, the FDM-DUO, the TX-500,
  the (tr)uSDX). Their addresses and speeds are the makers' published ones as remembered;
  only the radios named below have been tried. A wrong default costs nothing: BAUD and CI-V
  ADDRESS are in the form, and AUTO-DETECT finds both.
- **206 radios reached through Hamlib**: every radio in Hamlib's own list (release 4.7.1,
  `hertzmes/rig/hamlib_rigs.txt`) that has no driver here. They show "(Hamlib)" after the
  name. For these Hertzmes starts Hamlib's `rigctld` program by itself, on this computer
  only, and stops it when the radio is let go. **rigctld is not part of Hertzmes**: it comes
  with Hamlib (hamlib.github.io) and a copy comes with WSJT-X. If it is somewhere unusual,
  ADVANCED has a box for its folder and FIND HAMLIB says what was found. This path has only
  been run against a stand-in program: no rigctld was on the computer it was written on.
- **28 radios with no computer control**: handhelds and FM mobiles on a sound-card interface.

FIND RADIO (beside the list of saved radios) searches the whole library as you type: "ic
7300", "ft817", "ts 440", "orion". Or pick MAKER and MODEL as before.

**Favorites.** Once a radio has connected, it can be made a favorite: the star button beside
the radio's name on the RIG page, or FAVORITE in SETUP > RADIOS. Favorites are marked with a
star and listed first in the RIG page's list, in SETUP's list of saved radios, and at the top
of the MAKER list (FAVORITES) and of their own maker's models. They are kept, so they are
there when the program is next opened. A radio that has never connected cannot be made a
favorite; the program says so.

**A radio that is not in the list, or is very old.** Under MAKER > Generic there are ways in
by the kind of commands the radio takes: Icom CI-V (and "older radio, no transmit command"),
Kenwood (and "older radio, 4800 baud, 2 stop bits"), Elecraft-compatible, Yaesu new CAT,
Yaesu 5-byte CAT (FT-817 family), "Hamlib, by its rig number" for a radio only a newer
Hamlib knows, a rigctld that is already running, and "No CAT" for sound and a keying line
alone. ADVANCED then holds what an old or home-made radio may need:

- DATA BITS, PARITY, STOP BITS and HANDSHAKE (RTS/CTS or XON/XOFF) of the serial port;
- DTR LINE and RTS LINE HELD ON, for a level converter that takes its power from one of
  them (the program refuses to hold on the line that keys the transmitter);
- WAIT FOR AN ANSWER, for a slow radio, and PAUSE AFTER A COMMAND, for one that cannot take
  commands back to back;
- HAMLIB RIG NUMBER and EXTRA OPTIONS FOR RIGCTLD.

Everything left at USUAL changes nothing. With a separate PTT PORT, CI-V ADDRESS, the PTT
METHOD and the BAUD already in the form, that covers the settings such radios are known to
need. The IC-735's four-byte frequencies are allowed for in its own entry.

The QRP Labs QMX driver has been checked on a real radio (auto-detect, frequency, mode,
CAT PTT, receive audio and a tone transmission into a dummy load). The Xiegu X6100 driver
has been checked on a real radio too (see below). The other drivers are verified against
protocol emulators in `tests/` only. Test PTT into a dummy load the first time you key a
new radio.

**Split.** If the radio is in split it transmits on its other VFO, not on the frequency
displayed. The status strip then shows, in red, the frequency it will transmit on
(`SPLIT: TX 14.07400`), a SPLIT OFF button appears on the RIG page (one tap puts transmit
back where you are listening), and a digital transmission started in split puts up a
message saying where it is going. The transmission still goes out, because working split
can be what you mean. Split is read from QRP Labs, Kenwood, Elecraft, Xiegu and newer
Icom radios; older Icoms and Yaesu radios cannot be asked. Checked on a real QMX: it was
found in split (listening on 14.077, set to transmit on 14.074), Hertzmes showed both
frequencies, and SPLIT OFF ended it. For the other makes this follows their documented
commands and is tested against emulators only.

If PTT is on but the radio itself reports that it is receiving, a red message says that
nothing is going out. That is noticed straight away on the X6100 and the QMX, and on
other radios once they have been seen to report transmit.

**A radio with no CAT** (a handheld such as a Baofeng, or any FM set, on a Digirig or
similar sound interface): SETUP > RADIOS, maker Generic, model "No CAT: audio + PTT line".
CAT PORT is then the interface's serial port, whose RTS line keys the radio; choose the
interface's two sound devices as well. Hertzmes cannot tune such a radio: the frequency it
shows is a note of where you put it (the SAT page keeps it for you), so that the log knows
the band. Not yet tried on a real handheld.

The TYT TH-9800 (10 m, 6 m, 2 m, 70 cm) and Baofeng handhelds have entries of their own
under their makers' names: the RIG page then offers only the bands the radio has, notes
each band's FM calling frequency when its button is tapped, and offers only the FM modes.
A Digirig needs Silicon Labs' CP210x driver before Windows gives it a COM port; without it
the sound works but nothing can key the radio.

**A Digirig Lite (and other interfaces that key by the sound chip).** A Digirig Lite is a
sound chip and nothing else: no serial port, so no RTS line and no driver to install. It keys
the radio with a pin of the chip itself (GPIO 3 of the CM108B: what other programs call
"C-Media PTT", "PTT by GPIO" or "CM108 PTT"). In SETUP > RADIOS choose PTT METHOD "Digirig
Lite pin" and the interface's two sound devices; CAT PORT stays empty. The sound devices are
also how Hertzmes knows WHICH interface to key when two are plugged in (a Digirig Mobile has
the same sound chip), so they must be the interface's own, not "system default". For the
usual handheld, the one with the Kenwood two-pin speaker-microphone plug (Baofeng, TYT,
Kenwood, Wouxun, Quansheng), there is the model "Handheld, Kenwood two-pin plug" under
Generic: 2 m and 70 cm, FM, tuned by hand. Quickest: plug the Lite in and tap AUTO-DETECT.
When no radio answers CAT and such an interface is connected with no Digirig Mobile beside
it, the form is filled in for that handheld; check it and SAVE. Everything a keying line
does applies to the pin: the TX watchdog, STOP TX, and it is put low when the radio is
connected, disconnected or the program closes. `devtools\cm108_check.py` lists the
interfaces, measures the receive level, and (only with `--allow-tx`) keys for a few seconds.
Tried on a real Digirig Lite (2026-12-02): the interface was found, matched to its sound
devices, and its pin and sound driven by the program. It has NOT yet keyed a radio through
the right cable: that evening's trials with a TYT MD-UV390 Plus were made, as it turned out,
with a phone-style cable (below) in place of Digirig's, and with that cable the radio only
transmitted with its own VOX on, faintly. Use Digirig's own cable for the radio (for these
handhelds the Kenwood / Baofeng two-pin "K1" data cable), and do not go by the interface's
receive sound going quiet to tell whether the radio is transmitting: only a second receiver
shows that.

**Phone-style cables (BTECH APRS-K1 and the like).** These are made for a phone's or a
laptop's headset socket, not for a Digirig: they have no PTT wire, they rely on the radio's
own VOX, and their plug is wired differently (a phone plug has ground where a Digirig has
PTT), so in a Digirig or Digirig Lite they do not work. Plug such a cable into the computer's
headset socket instead, switch the radio's VOX on, and make a preset with PTT METHOD "None
(VOX)" and the computer's own headset sound devices. Hertzmes then plays a short tone before
each sound-card transmission (setting `vox_lead_ms`, 600) so that the VOX has keyed before
the message begins. Two things to know: every sound the computer makes goes to the radio and
keys it, and the TX watchdog cannot unkey a radio that keys itself. Not yet tried on a radio.

**A handheld's programming cable** (the USB cable that comes with a TYT and similar radios)
carries data to the radio's processor for reading and writing its channel memory. It carries
no sound and cannot key or tune the radio, so it cannot connect the radio to Hertzmes for
operating. Hertzmes does not program channels through it (not built).

One thing to know about a Digirig Lite: it also keys the radio by itself whenever there is
sound on the RIGHT channel of its playback device (its "PTT by tone"; seen on the real one,
it lets go within half a second of the sound ending). Hertzmes does not rely on that, but its
transmit sound is on both channels, so the two agree. Anything else that plays sound to that
device, a Windows notification for one, would key the radio too, and the TX watchdog knows
nothing of it: do not let the Lite be Windows' default playback device (Windows tends to make
it so when it is plugged in; Hertzmes says so when you connect a radio whose sound interface
is the default speaker). The Lite has a solder pad for switching that keying off. A radio's own VOX is a third thing: with the MD-UV390's
VOX on, a loud tone from the interface did not key it.

**Windows and a radio's sound.** Windows runs its own "audio enhancements" on a microphone
input, noise suppression among them, and to that a receiver's hiss, a packet burst or an
SSTV picture is all noise: on a Digirig it faded open-squelch hiss to nothing within three
seconds. Hertzmes therefore opens a radio's sound device "raw" (unprocessed), both ways; the
computer's own microphone and speaker, used for VOICE, are opened the ordinary way. Set the
Windows input level of the interface so that open-squelch hiss peaks around -10 dB on the
DIGI page's level reading: a Digirig on a TM-V71A's DATA socket clipped at Windows'
72 percent and was right at 10 percent.

**Windows' own sounds kept off the radio.** Windows makes a sound interface its default
speaker and microphone the moment it is plugged in. For a radio's interface that is wrong:
every sound the computer makes goes into the radio's transmit audio, and the "computer's own"
microphone that VOICE listens to turns out to be the radio. Hertzmes looks after this itself.
It remembers which speaker and microphone are the computer's own, and when Windows changes
its default to a radio's interface it puts the default back and tells you. If it does not
know yet which device is the computer's own, it asks once. SETUP > STATION has the two
choices (THIS COMPUTER'S SPEAKER, THIS COMPUTER'S MICROPHONE: choosing one also makes it
Windows' default) and the switch WINDOWS SOUND: KEEP OFF THE RADIO; with the switch off
Hertzmes only warns. A radio's devices are the ones your presets name as AUDIO FROM / TO
RADIO, and any interface with a C-Media keying chip. Windows offers no official way for a
program to change the default device; Hertzmes uses the same internal interface as Windows'
own settings page and the usual device-switching tools (tried on Windows 11). If a future
Windows refuses it, Hertzmes says so and you change it in Windows' sound settings.

**A radio's sound devices are filled in for you.** With one radio sound interface connected,
a new preset in SETUP > RADIOS gets that interface's two sound devices by itself, and
AUTO-DETECT says so; with two connected you choose.

**Voice through the computer.** A sound interface takes the radio's speaker and microphone
sockets, so VOICE on the RIG page (LISTEN on the SAT page) plays the radio on the
computer's speaker, and while that page's PTT or TALK button is held the computer's
microphone goes to the radio. The microphone is passed on for those buttons only, never
for a transmission keyed by a digital mode or the mail gateway, and keying goes through
the same TX watchdog as everything else. It needs the preset to name the radio's own
sound devices, and Windows' default microphone and speaker to be the computer's own.
Tested against stand-in sound devices only.

**A transmission into no antenna is stopped.** Some radios report their SWR meter over CAT
while they transmit (Yaesu's FT-891 and its relatives do). When that meter sits at the top
of its scale, which is what a missing antenna, a broken cable or a failed load looks like,
Hertzmes stops the transmission it started after about half a second, says why, and does not
key the radio again for 15 seconds, so that the mail gateway, a beacon or a contact in
progress does not go on sending into nothing. A transmission you key yourself at the radio is
not touched, and an antenna that is merely poor is only warned about (on the DIGI page), not
cut off. Setting `swr_protect` (on). Seen to be needed on a real FT-891, whose meter read
full scale with HI-SWR on its screen while the program carried on; the stop itself has only
been tried against a stand-in radio.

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

### Yaesu FT-891

Tried on a real FT-891 (2026-12-02) on a dummy load. The radio's own USB socket gives two
serial ports: choose the one Windows calls "Enhanced COM Port" as CAT PORT (the "Standard"
one only carries keying lines, and Hertzmes refuses it as a CAT port), at the speed of the
radio's menu 05-06 (38400 here). PTT METHOD "CAT command"; the sound devices are the sound
interface's on the DATA socket. For sound-card modes put the radio in a DATA mode with menu
08-09 DATA IN SELECT on REAR.

What was seen: frequency and mode read and set, and one transmission keyed by CAT with the
program's own sound, during which the radio reported that it was transmitting and its ALC
and power meters followed the audio. The ALC began to work at about a tenth of full audio:
start with a low TX level and leave the automatic level on. The SWR reading over CAT is the
radio's real SWR meter: it read full scale while the radio's own screen showed HI-SWR (why
it did, on what was meant to be a dummy load, was still being looked into). Not settled: the radio shows a frequency 700 Hz
lower in DATA-USB than in USB, which has not been checked against where a digital signal
really lands. Not tried: Morse from the radio's keyer, split.

### Kenwood TM-V71A (and TM-D710)

The two-band FM mobile, which receives on one band while it transmits on the other. Its PC
socket goes to a Digirig's serial side and its DATA socket to the Digirig's sound card.
SETUP > RADIOS, maker Kenwood, model TM-V71A: the Digirig's COM port, the baud rate (it has
to match the radio's menu 519, which takes effect when the radio is next switched on; AUTO-DETECT tries
57600, 38400, 19200 and 9600 with a question that only reads), the Digirig's two sound
devices, and the PTT method. On the radio this was tried with, one look at it took about
270 ms at 9600 baud and 170 ms at 57600: use 57600.

**The Digirig has to be the RS-232 kind for this.** The radio's PC socket speaks RS-232
levels. Digirig's cables for this radio need a Digirig Mobile "preconfigured for RS-232"
(or with its solder bridges changed); a standard one gets no answer at all from the PC
socket, and nothing on the case tells the two apart. With a standard Digirig choose the
model "TM-V71A / TM-D710 (no CAT: DATA socket only)" instead: sound and keying through the
DATA socket, tuned by hand at the radio like any radio with no CAT. That way was tried on
a real TM-V71A (receive sound, keying and a tone sent, 2026-12-01). The program then
cannot read where the radio is, so it cannot refuse to key outside the amateur bands.

**Tried on a real TM-V71A (2026-12-01)**, through a Digirig changed to RS-232, at 9600 baud and then 57600:
reading and setting both sides, the PTT band, power, tones, the transmit check, and short
identified transmissions keyed both ways, from the driver and through the program's own
radio manager and sound engine. The radio went on answering while it transmitted. Not yet
tried on it: a satellite pass on both bands, transmitting on one band while listening on
the other, writing memory channels, the TM-D710. The driver is written from LA3QMA's command
reference (github.com/LA3QMA/TM-V71_TM-D710-Kenwood, revision 11) and from Hamlib's driver
for the same radios, and is also tested against a pretend TM-V71A
(`hertzmes/rig/tmv71_sim.py`), which now answers as the real one did. Every command sent to
the radio is written out in the first section of `hertzmes/rig/kenwood_tmv71.py` and nowhere
else, so the wording can be checked and put right in one place.

**The radio has no command that reads its S-meter.** All it will say is whether each band's
squelch is open, so the panel shows BUSY or quiet for each band, not a meter.

**The panel.** While this radio is connected the RIG page shows, in place of the HF bands
and modes: both bands (frequency, mode, BUSY or quiet, tone, repeater shift, and which one
transmits); tap a band to type its frequency. Below them: MAIN (which band is the main
receiver, and so the satellite downlink; the other is the uplink), TX (which band
transmits), PWR (HIGH, MEDIUM, LOW for the band that transmits), PTT (MIC or DATA, below),
DUAL / ONE BAND, EVENTS and STOP TX. A band marked DATA is the one the sound interface
works on (DATA TX and DATA RX when the radio's menu splits them).

**Two ways to key it.** PTT: MIC sends the radio the TX command, and it transmits its own
microphone. PTT: DATA keys the DATA socket with the Digirig's RTS line, and the radio
transmits the computer's sound (digital modes, or TALK through the computer). The radio
then transmits on its DATA BAND (menu 517) whatever its PTT band is, and the sound the
computer hears is that band's too. The program reads that menu setting from the radio (it
never writes the menu), shows it on the panel, and counts that band as the one that
transmits. Set MAIN to the same band, so that the frequency the program shows and logs is
the one the computer is working on. To use the two bands separately through the computer,
choose "A TX, B RX" or "A RX, B TX" in the radio's menu 517.

**Where it will transmit.** A radio opened up for MARS / CAP transmits well outside the
amateur bands, so the program refuses: it will not key the radio, and will not set a
transmit frequency, unless the frequency is inside 144-148 or 430-450 MHz (the band edges
themselves are refused too). The radio is asked afresh where it is each time, a repeater
shift is taken into account, and when keying through the DATA socket it is the DATA band
that has to be inside (both bands, if the radio will not say which that is). If the radio's knob
is turned out of band during a transmission, the transmission is stopped. Receiving is
allowed wherever the radio tunes; the panel marks such a band NO TX HERE.

**Stopping.** STOP TX unkeys by every means at once (the RX command and the keying lines),
whatever the program believes the radio is doing. PTT is released when the radio is
disconnected, when the program closes, when the radio stops answering (at the second
unanswered look, about half a second), after the TX watchdog's time, and, while a satellite
pass is being worked, if the SAT page's update stops for three seconds. Connecting always
sends RX first, in case an earlier crash left the radio keyed.

**Satellites.** DOPPLER > RIG on the SAT page puts the downlink on the MAIN band and the
uplink on the other, moves PTT to the uplink band, switches off any repeater shift there,
sets the uplink tone from the transponder on file (or none), and makes sure both bands are
on. Both frequencies are worked out from the range rate twice a second (setting
`sat_rate_hz`), each for its own frequency, rounded to the tuning step chosen in the
transponder window (5 or 6.25 kHz on this radio), and sent only when they have moved a
whole step. The uplink is kept right while you are not transmitting; while you are, the
downlink goes on being followed and the uplink is left alone until you unkey. Switching
DOPPLER off puts PTT back on the MAIN band. The rotator is still sent its bearing once a
second, exactly as before.

**Records and reminders.** Every tuning and PTT event, for any radio, is written with the
time (UTC) to `radio_events.log` in the data folder (EVENTS on the panel shows the latest).
During speech keyed from the program (the RIG page's PTT, the SAT page's TALK) a message
and a beep remind you to give your callsign a minute before each ten minutes is up
(setting `id_reminder_min`; 0 switches it off). Digital modes send the callsign themselves
and are not counted.

**Through Hamlib instead.** Model "TM-V71A via Hamlib" talks to `rigctld -m 2034` like any
Hamlib radio. It has no band panel, and it can judge the transmit frequency only by what
rigctld reports, so the out-of-band refusal is weaker there. The native driver is the one
to use.

**To check on the first trial with the radio** (into a dummy load): that it identifies and
both bands read; what it answers to TX and RX; whether it takes a frequency on a band the
side is not already on, or wants the band chosen on the radio first; whether the receive
band can be retuned during a transmission; that the tone number sent gives the tone asked
for; and which power level the radio calls MEDIUM.

## Layout

    hertzmes/rig/      CAT drivers, auto-detect, presets, connection manager
    hertzmes/ui/       touch interface (PySide6)
    hertzmes/audio.py  sound-card engine, spectrum, simulated band
    hertzmes/modem/    keyboard modes (PSK31, RTTY)
    hertzmes/ft8/      FT8/FT4 codec, decoder, contact sequencer
    hertzmes/js8/      JS8 frames, dictionary compression, decoder, station logic (GPLv3)
    hertzmes/winlink/  Winlink message format, B2F protocol, mailbox
    hertzmes/tnc.py    VARA and ARDOP modem links
    hertzmes/gateway.py  mail gateway: radio to e-mail and back through your own mail account
    hertzmes/simband.py simulated band for the SIMULATOR radio
    hertzmes/secure.py encryption, signing, keystore
    hertzmes/sat.py    SGP4 tracking, passes, satellite frequencies, Doppler, tuning plans
    hertzmes/voice.py  speech through the computer for a radio on a sound interface
    hertzmes/sdr.py    SDR receivers (RTL-SDR, HackRF) as a source of receive audio; listening modes
    hertzmes/scan.py   band sweeps, picking signals out of a spectrum, the offline frequency guide
    hertzmes/sigstore.py  bookmarks, signals heard, recordings and playback, decoded text
    hertzmes/decoders.py  runs the decoders on what the SDR hears; the aircraft view
    hertzmes/ax25.py   packet radio (AX.25, Bell 202) and APRS, both ways
    hertzmes/same.py   NOAA Weather Radio alert bursts
    hertzmes/ais.py    ship position reports
    hertzmes/adsb.py   aircraft position reports (Mode S extended squitter)
    hertzmes/cw.py     Morse, both ways
    hertzmes/df.py     direction finding with a rotator
    hertzmes/tracks.py    everything heard that says where it is, for the MAP page
    hertzmes/mapdata.py   towns and borders for the maps (places.json, Natural Earth)
    hertzmes/calib.py     a receiver's frequency error, from a time station's carrier
    hertzmes/rotor.py  rotator drivers
    hertzmes/openrotator.py      Open Rotator: links, status, tools, firmware check
    hertzmes/openrotator_sim.py  pretend Open Rotator controller
    hertzmes/fwloader.py         firmware loader for the Open Rotator's ESP32
    hertzmes/ui/rotator_tools.py ROTATOR TOOLS window and the loader window
    firmware/prebuilt/            ready-built firmware image and its manifest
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
    hertzmes/hamqth.py    HamQTH.com: callbook lookups and its logbook
    hertzmes/lotw.py      LoTW: confirmations and the list of LoTW users
    hertzmes/secretstore.py  API keys and passwords, protected by Windows
    hertzmes/timesync.py  station clock: internet time, GPS, decoded signals

## Satellites

The SAT page lists the satellites in the stored orbital elements (UPDATE ELEMENTS fetches
the amateur set from CelesTrak), those with frequencies on file first.

**Frequencies.** `hertzmes/sat.py` holds AMSAT's FM and linear satellite frequency
summaries as they stood on 15 November and 31 October 2026: uplink, downlink, the CTCSS
tone the uplink needs, SO-50's arming tone, and each linear transponder's passband and
whether it inverts. Two ISS downlinks (pictures on 145.800, packet on 145.825) are ARISS's
long-standing ones and are not from those pages. The button under the frequencies names
the transponder in use; tapping it opens a window to choose another (the choice is kept
per satellite) and to read what it needs. Satellites come and go: check AMSAT's status
page before relying on one.

**Doppler.** RECEIVE ON and TRANSMIT ON are what the radio has to be on at this moment:
the receive frequency goes up while the satellite approaches and the transmit frequency
goes down by the same proportion, and the other way once it has passed.

- A radio with CAT: DOPPLER > RIG sets the mode, keeps the receive frequency within
  250 Hz (FM) or 20 Hz (SSB), and puts the radio in split with the uplink on its other VFO.
  It never retunes during a transmission, and switching it off takes the radio out of
  split again. A transmit frequency of its own is sent to Icom (command 25h), Kenwood,
  Elecraft and Hamlib radios; on Yaesu radios only receive is tuned and you set the uplink
  yourself. Linear transponders are tuned to the middle of their passband. All of this is
  tested against the simulator and by the bytes sent: no radio with a satellite band has
  been connected yet.
- A two-band FM radio (Kenwood TM-V71A): the downlink goes on one band and the uplink, with
  its tone, on the other, both to the radio's tuning step, and the downlink is followed
  during a transmission as well. See "Kenwood TM-V71A" under Radios.
- A radio tuned by hand: the button reads DIAL PROMPTS. The two frequencies are shown to
  the radio's tuning step (5 kHz unless changed), and each time the radio has to be moved
  a message says so, with a beep. The transponder window lists the whole next pass
  beforehand, as the handful of frequency pairs to store as memories. An FM uplink on 2 m
  is left alone (it is never more than about 3.5 kHz off, which is the usual practice);
  one on 70 cm is stepped like the receiver.

**Weather pictures.** NOAA-15, 18 and 19, the satellites that sent APT pictures on
137 MHz, were all switched off for good in 2025 (18 in June, 19 and 15 in August), so
there is nothing left on the air for an APT decoder to receive and Hertzmes has none. The
Russian Meteor-M satellites still send pictures on 137 MHz, but digitally (LRPT) in a
signal about 120 kHz wide: that needs a software-defined receiver, not a radio's speaker
audio. ISS picture events are sent in SSTV mode PD120, which the SSTV screen does not
decode yet.

## Morse (DIGI > CW)

The waterfall picks the signal (a tap puts the decoder on it); the copy runs underneath,
with the sending speed. Eight one-tap phrases (CQ, ANSWER, REPORT, TU 73, QRZ?, AGN?, MY
CALL, QRL?) fill in both callsigns and the report; any other text goes in the box with
SEND to its right. The contact in progress (CALL, report sent and received) is on the
right: "DE K1ABC" in the copy fills the callsign by itself, double-tapping a callsign in
the copy takes it, and LOG opens the check-and-save window (nothing is logged without it).
HEAR plays the band on the computer's speaker as well; the decoder always gets the audio
untouched. Sending is the tone through the sound card into a radio in USB or DATA mode,
keyed through the rig manager (TX watchdog); free text goes through the armed protection,
the phrases (which identify the station) always in clear. Keying a radio's own CW key
input over CAT is not built.

## Noise reduction (NR)

Everything a person LISTENS to can have static and hiss taken out: VOICE on the RIG page,
LISTEN on the SAT and SCAN pages, HEAR on the CW page. One switch, NR, shown on each of
those pages, on unless switched off. It never touches what the computer works on: the
decoders, the waterfall, recordings and the microphone's way to the radio get the audio
exactly as it came. It turns plain noise down by about 17 to 19 dB and keeps speech and
keyed Morse at their level. Like every method of its kind it also takes out a whistle that
never stops (a heterodyne), since that is part of the background to it.

## Notes for each radio

SETUP > RADIOS has a NOTES box for each radio: reminders of settings that have to be made on
the radio itself, which the computer cannot reach (a data menu, the squelch, the power).
NOTES on the RIG page shows them, and they come up once per connection when the DIGI page is
first opened with that radio.

## Packet radio and APRS (the APRS button)

Packet used to be a mode of the DIGI page (PKT). Since December 2026 all of it is on the map
page, which has a button of its own down the side, APRS: position, beacon, messages, texts to
a telephone and objects as described under "MAP" below, and in MY APRS three things that came
across from the old screen. PACKETS HEARD lists every packet the radio hears while the page
shows, whatever it is (also packets that are not APRS, and what a digipeater repeated).
PACKET TOOLS holds the DIGIPEATER, the SPEED (1200, or 9600 through a radio's 9600 data
port) and SET UP FOR THE SPACE STATION. Everything is transmitted through the rig manager, so
the TX watchdog applies, and message text goes through the armed protection.

## MAP: everything that says where it is

MORE > MAP shows, on one map, every APRS station and object heard (by an FM radio on
DIGI > PKT, or by the SDR), every ship (AIS) and every aircraft (ADS-B), each with a short
trail of where it has been, and this station. The list beside it is nearest first; tap a
line or a mark for its details, distance and bearing. APRS / SHIPS / PLANES choose what is
shown; ALL zooms to fit everything; HOME goes to this station. LISTEN 1090 puts a HackRF
on 1090 MHz for aircraft while the page is open (and lets it go when you leave). Aircraft
are forgotten five minutes after they were last heard, ships after an hour, APRS stations
after three hours.

**The map is a street map in colour, and needs no internet.** Everything it draws comes
with the program (`hertzmes/basemap`, about 31 MB):

- land, sea, lakes and rivers, and the built-up area of towns;
- country borders, state and province borders, and every US county, with the county's name
  once it is large enough on the screen to hold it;
- highways: in the United States every interstate and freeway (orange, with its number on
  a blue shield), every US highway (yellow) and, close in, every state highway (white),
  with their numbers; elsewhere the main roads, without numbers;
- 162,000 towns of a thousand people or more, the larger ones first as you zoom in.

Drag to move; + and - (or a mouse wheel) to zoom, from the whole world down to about ten
metres to the pixel; a scale in miles and kilometres sits bottom left. DARK draws the same
map in dark colours, and the night theme draws it in red only.

How good it is: US roads and county lines are the Census Bureau's own and are within a
few tens of metres. Coastlines, lakes, rivers, built-up areas and roads outside the United
States are Natural Earth's 1:10 million data, good to a few hundred metres, so close in a
shore or a foreign road can sit visibly off. There are no streets inside towns, no
buildings and no street names: it shows where the towns, counties and main roads are, not
how to find a house.

Where it comes from: Natural Earth (public domain, naturalearthdata.com); the US Census
Bureau's 2023 cartographic boundary files and TIGER/Line primary and secondary roads
(public domain); town names and populations from GeoNames (geonames.org, licensed
CC BY 4.0). `devtools/build_basemap.py` makes the files from those downloads and says
which ones. The GRID and PROP maps are the older plain ones (`hertzmes/places.json`).

## SCAN: finding, naming and hearing signals with an SDR alone

An SDR does not need a transceiver beside it. SETUP > RADIOS, maker SDR, gives a preset
for the receiver by itself (which device it is, is chosen in SETUP > SDR). Such a radio
is receive only: PTT, TALK and every digital mode's transmit button refuse, with a
message, and nothing is keyed. The RIG page tunes it, the DIGI page decodes through it,
and the SCAN page is made for it. None of this uses the internet.

- **LIVE** shows everything the receiver delivers around the frequency it is on: 2.4 MHz
  with a HackRF, 240 kHz with an RTL-SDR. A spectrum line sits over a waterfall; the
  frequency scale is in MHz.
- **SWEEP** (HackRF only) runs the HackRF's `hackrf_sweep` program across a whole band,
  several times a second: FM broadcast, aircraft, 2 m, VHF 136-174, 70 cm, UHF 400-520,
  30-520, 30-1000 MHz or HF. Passes are averaged, which steadies the noise.
- **SIGNALS FOUND** lists what stands out of the noise (8 dB or more), strongest first,
  with what each probably is. That comes from a frequency guide inside the program
  (`scan.BANDPLAN`: United States allocations, written from general knowledge as a guide,
  not from a licence database) and from the signal's own width.
- Tap a signal in the list, or on the waterfall, and the receiver goes there, in the mode
  that fits; the text under the list says what it is and what Hertzmes can do with it. A
  frequency read from a sweep is only good to a few kHz, so the live view then finds the
  signal exactly. LISTEN plays it on the computer's speaker (it ends a sweep: a HackRF
  cannot sweep and listen at once).
- Listening modes: NFM, AM, WFM (broadcast), USB, LSB. In USB or LSB the DIGI page's
  decoders work on what the SDR hears: FT8, FT4, JS8, PSK31, RTTY and SSTV.
- A HackRF hears its own 10 MHz clock on every multiple of 10 MHz (150.000, 160.000,
  440.000...). Narrow signals there are listed as "HackRF's own clock?".

**WIDE** (HackRF only) sweeps 20 MHz centred on wherever the receiver was tuned: wider
than LIVE's 2.4 MHz, at the cost of not listening meanwhile.

**What the page keeps.** The box above the list chooses what the list holds:

- SIGNALS FOUND: what stands out now.
- BOOKMARKS: frequencies you named. SAVE (with a signal chosen) makes one; tapping one
  goes there; SCAN steps through them, waits on each narrow-FM one for its squelch and
  stays where someone is transmitting, three seconds past the end of each transmission.
- HEARD BEFORE: every signal the page has ever found, one line per frequency, with when
  it was last there and how often (`signals_heard.json` in the data folder).
- MESSAGES DECODED: the text the decoders produced, newest first (also appended to
  `decoded.log` in the data folder).
- RECORDINGS: REC records what the receiver delivers (up to 15 minutes, about 2 MB a
  second) into `recordings\` in the data folder: the samples themselves, plus the audio
  as a WAV file any player opens. Tapping a recording plays it IN PLACE OF the receiver,
  round and round: it can be retuned by up to 100 kHz, heard in another mode, and
  decoded again. BACK TO THE RECEIVER is the first line of the list while one plays.

**What is decoded, with no internet.** Whatever the SDR is listening to is also handed to
the decoders, on a thread of their own; what they make of it appears under MESSAGES
DECODED and is appended to `decoded.log`:

- Packet radio and APRS (1200 baud, in narrow FM anywhere: 144.390 for APRS, 145.825 for
  the space station's digipeater): positions, messages, status, weather, objects.
- NOAA Weather Radio's alert bursts (SAME): what the alert is, who issued it, for which
  states and how many areas, and for how long. An alert also comes up as a red banner on
  whatever page is showing. County names are not known to the program, only their numbers.
- Ship positions (AIS) while tuned to 161.975 or 162.025 MHz in narrow FM.
- Morse, in USB or LSB, when DECODE MORSE is switched on in SETUP > SDR (it is off because
  it prints nonsense on speech).
- AIRCRAFT, at the top of the SCAN page: a HackRF by itself on 1090 MHz, decoding ADS-B
  into a table of the aircraft in range (callsign, height, speed, heading, position, and
  distance and bearing from your grid). At the HackRF's two million samples a second a
  little over half of all frames can be read, which is plenty to follow aircraft.
- In USB or LSB the DIGI page's own decoders also work on what the SDR hears: FT8, FT4,
  JS8, PSK31, RTTY and SSTV (now including PD120, the mode the space station sends).

- Broadcast FM's station name and text (RDS / RBDS, with US call letters), in WFM.
- NAVTEX marine safety messages (518, 490 and 4209.5 kHz) and HF weather fax charts, in
  USB. Charts are saved as pictures in `pictures\` in the data folder.
- These also work from a transceiver's own sound card while the DIGI page runs it (NAVTEX
  and fax from the QMX or X6100, packet and weather alerts from an FM radio), not only from
  an SDR.

Pagers, phones, television, trunked and encrypted traffic are outside what this program
is for.

Every one of these decoders has been tested against signals made by its own encoder, sent
through the program's FM receiver chain, and against published example messages. None has
yet met a live signal off the air.

Tried on a real HackRF One with no antenna on it: a sweep of 88 to 108 MHz took well
under a second for seventeen passes and found a dozen FM broadcast stations. Listening
through the SCAN page on the real device, and anything on an antenna, is still to be tried.

## SDR receiver (RTL-SDR)

An SDR (an RTL-SDR dongle or a HackRF One) can be the receive side of any radio preset. It is tuned by the computer, so on a
satellite pass it follows the Doppler shift exactly while a hand-tuned transmitter stays
where it is, and it goes on receiving while the transmitter is keyed.

- SETUP > SDR holds the address of `rtl_tcp` (the small server that comes with the RTL-SDR
  tools; the dongle needs the WinUSB driver, put on once with Zadig), the tuner gain, the
  frequency correction, and TEST. Hertzmes does not start `rtl_tcp` itself yet.
- In a radio's preset choose "SDR receiver" as AUDIO FROM RADIO. From then on the SDR
  listens wherever that radio is tuned (for a radio with no CAT: wherever the RIG page or
  the SAT page says it is), and its audio goes to everything that takes receive audio: the
  waterfall and every decoder on the DIGI page, and VOICE / LISTEN. Transmit audio and
  keying still go to the radio.
- On the SAT page with such a preset, RECEIVE ON is exact and is followed automatically;
  only the transmit frequency is prompted for.
- Voice has a squelch (silence instead of noise between signals; it can be switched off)
  and HEAR WHILE TALKING, which keeps the speaker on while you transmit so that you hear
  your own downlink from a satellite. Use headphones with it, or the speaker feeds the
  microphone.
- Narrow FM only so far, on 24 to 1766 MHz. The dongle is tuned 60 kHz to one side of the
  wanted signal to keep its own centre spike out of the channel.

**HackRF One.** Choose HACKRF ONE as RECEIVER in SETUP > SDR. Hertzmes then starts the
HackRF's own program, `hackrf_transfer`, itself, and only ever with `-r` (receive): the
HackRF is never made to transmit, and its RF amplifier is left off. The program comes with
the HackRF tools; on Windows the HackRF project points to radioconda for them. If TEST
cannot find it on the PATH or in radioconda's usual place, give its place in the box.
`hackrf_transfer` cannot change frequency while it runs, so the HackRF is left on one
centre frequency at 2.4 million samples a second and the wanted signal is picked out in
software: a satellite's Doppler shift, or a move of a few hundred kHz, costs nothing, and
only a bigger move restarts the program (about a second). The gain setting moves the LNA
(0 to 40 dB in steps of 8; AUTOMATIC means 24 dB) with 20 dB of baseband gain. The
HackRF's makers recommend 8 million samples a second or more; at 2.4 million strong
signals a megahertz or two away are filtered less well than they could be.

`hertzmes/sdr.py` is written from rtl_tcp's protocol and hackrf_transfer's options and is
tested against stand-ins (`tests/rtl_server.py`, `tests/fake_hackrf.py`): neither a real
dongle nor a real HackRF has been received through it yet.

## Pictures (MORE > PICTURES)

Every picture the program has received, newest first, in one list: weather fax charts
(`pictures\` in the data folder), Meteor pictures (beside their recordings in
`recordings\`) and SSTV pictures (`Documents\Hertzmes\sstv`). Tap one to see it, drag to
move about in it, + and - to zoom, FIT to see it whole; DELETE (asks first) and OPEN FOLDER.

## Your own satellite frequencies

Satellites change frequencies and new ones go up. In the SAT page's transponder window,
MY FREQUENCIES takes your own downlink, uplink, uplink tone and mode (FM, or USB for a
linear transponder, taken as inverting) for that satellite. They come first, ahead of the
built-in AMSAT entries, and everything (Doppler, dial prompts, AUTO) uses them. Leaving the
downlink empty forgets them.

## Calibrating the SDR off the air

SETUP > SDR > CALIBRATE tunes the SDR receiver to a time station (WWV and WWVH on 2.5, 5,
10, 15 and 20 MHz, CHU on 3.33, 7.85 and 14.67 MHz), whose carrier is as exact as an atomic
clock makes it, measures where the receiver hears it (to a fraction of a hertz), sets the
correction in parts per million, and listens again to make sure it helped. Receivers
differ in which way they count that correction, so if the first try made things worse it
tries the other way. It needs an antenna that hears the station. Tested with a pretended
receiver 4 ppm out, both ways round.

## Unattended satellite passes (SAT > AUTO)

With an SDR receiver connected as the radio, AUTO waits for the chosen satellite to rise,
then switches on Doppler following (and ROTOR TRACK, if a rotator is connected), records
everything the receiver delivers until the satellite sets, and stops. Other pages can be
used meanwhile. The recording is listed under SCAN > RECORDINGS. For a Meteor weather
satellite (WEATHER PICTURES on the transponder button: UPDATE ELEMENTS now also fetches
CelesTrak's weather satellites) the receiver is set wide and centred, and after the pass
the recording is handed to the picture decoder; the picture is saved beside the recording
as a PNG. A pass can take 20 minutes and about 2 MB a second of disk.

## Rotators

**FIND DIRECTION** (ROTOR page) turns the antenna once round in steps of 15 degrees while
an SDR receiver measures the signal it is tuned to, draws strength against bearing, says
which way the signal was strongest (and how clear the peak was) and turns the antenna
there. It needs a rotator, an SDR receiver connected as the radio, an antenna that favours
one direction, and a signal that stays on the air for the minute and a half it takes.
Tested against the simulated rotator with a pretended antenna pattern only.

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
- ROTATOR TOOLS on the ROTOR page, disabled while a pass is tracked (STOP always works):
  - OPERATE: CLEAR FAULT, SET NORTH (with the bearing the antenna is pointing at),
    SET LEVEL, MOTORS OFF / ON.
  - SET UP, for a newly built rotator: hold-to-jog buttons for each axis (they work before
    calibration; USB or Bluetooth link only, because the controller has no jog command on
    its network port), MEASURE for each axis, FLIP buttons for motor and encoder direction,
    and BATTERY CHECK off for a controller with no battery sense wire. A live line shows
    the motor count beside the encoder reading. SENSORS opens a live read-out of the two
    angle sensors for placing their magnets: for each one a word (GOOD, USABLE, TOO WEAK,
    TOO STRONG, NO MAGNET, NOT ANSWERING), what to do about it, the gain the chip is using
    (the bar; about the middle is right) and the field strength. Turn an axis one whole
    turn with the jog buttons there and it says whether the magnet is centred: on a centred
    magnet the field strength hardly changes on the way round. It needs firmware 1.2.1.
  - SETTINGS: every value stored in the controller, with what it is for; change one,
    reload, FACTORY DEFAULTS, RESTART.
  - FIRMWARE: the version on the controller, the version included, and the loader.
- On connecting, the controller's firmware version is compared with the copy in
  `firmware/OpenRotator/OpenRotator.ino`; if the controller is older you are told where
  that file is. Nothing is downloaded.

The firmware (version 1.2.1; it adds `$ENC`, which prints what each angle sensor says about its
magnet) is in `firmware/OpenRotator/OpenRotator.ino`. It is for an
ESP32 DevKit (ESP32-WROOM-32) with two NEMA 17 steppers on TMC2209 STEP/DIR drivers and two
AS5600 encoders on the output axes; the pin list is at the top of the file,
`rotator_wiring.svg` is the wiring diagram and `OpenRotator - Connection List.pdf` lists
every connection. As it stands the source has Bluetooth and WiFi switched ON and Ethernet
OFF (three `#define USE_...` lines): the simplified build has no W5500 module and no
battery sense divider. The Ethernet link in the table above needs its line set to 1 and
the firmware rebuilt. If the two radios together prove too much for a board, either can be
switched off in the controller (ROTATOR TOOLS > NETWORK) without rebuilding.

On a controller with no battery sense wire the battery reading is a floating pin (under a
volt). Hertzmes shows it as "Battery not measured" and does not warn about it; the
controller itself must have its battery check off (`batt_min` 0, the BATTERY CHECK button)
or it reports NOPOWER and refuses to move.

Firmware 1.1.1 added three things for a rotator that is still being built. Azimuth travel
(`az_min`, `az_max`) may be less than a full turn, and a target outside the travel goes to
the nearest end of it. A jog before calibration goes no further than the width of the
travel. And `enc_check` 0 makes the controller ignore its encoders, for bench work before
the magnets are fitted: no encoder or stall faults, position is only the step count,
calibration just declares where the antenna is and has to be done again after every
power-up or change of settings. It also fixed the encoder check, which latched a fault on
a single failed read instead of after a second of them.

Firmware 1.2.0 put Bluetooth and WiFi back in the build and added three things. The
controller takes a new program over whatever link it is connected by (see "Updating over
Bluetooth or WiFi" below). On WiFi it also answers to its name (`rotator-xxxx.local`), so
it can be found on a router's network. And `enc_check` can name one axis: 2 uses only the
azimuth encoder, 3 only the elevation one, for a rotator with one axis finished (set it on
the SETTINGS tab; the ENCODERS button shows it and puts it back to both). Before this, a
missing elevation sensor latched a fault that stopped azimuth as well.

### The controller's network (ROTATOR TOOLS > NETWORK)

Two ways to reach the controller over WiFi, chosen from Hertzmes over the USB or Bluetooth
link (or over WiFi itself):

- OWN NETWORK: the controller puts up its own network, `Rotator-XXXX` (default password
  12345678; type a new one in the PASSWORD box before pressing the button to change it).
  The computer joins that network and reaches the controller at 192.168.4.1:4533. That
  network has no internet.
- JOIN ROUTER: type your router's name and password and the controller joins it, so the
  computer stays on its usual network and keeps its internet. The tab then shows the
  address the router gave the controller, and USE ... FOR THE WIFI LINK puts it into
  SETUP > ROTATOR. The password goes to the controller and is kept only there. If the
  controller cannot join within 15 seconds of starting, it puts up its own network
  instead, so a wrong password never leaves it out of reach.

WIFI OFF and BLUETOOTH switch a radio off or on. Every change here takes effect when the
controller restarts (RESTART TO APPLY). Router names and passwords are limited to plain
ASCII without double quotes. Anyone who can reach the controller's network port can turn
the antenna and update its firmware: on its own network, change the default password.

### Setting up a newly built rotator

1. Load the firmware (below), connect over USB, open ROTATOR TOOLS > SET UP.
2. With no battery sense wire, switch BATTERY CHECK off.
3. While the mechanics are unfinished: BENCH LIMITS sets azimuth to 20 degrees either way,
   elevation to 0-20 degrees, and slow speeds. If the encoder magnets are not fitted yet,
   ENCODERS: USED / IGNORED switches the encoders off (the controller otherwise refuses to
   move with an encoder fault). Then SET NORTH and SET LEVEL declare where the antenna is.
   NORMAL LIMITS and switching the encoders back on undo both. MEASURE needs the encoders.
4. Jog each axis a little. AZ RIGHT must turn the antenna clockwise seen from above and
   EL UP must raise it. If an axis stops with a STALL fault straight away, that is the
   controller noticing that motor and encoder disagree: CLEAR FAULT and go on. A step
   count that moves does not prove the shaft moved: mark the shaft and look.
5. MEASURE each axis. It turns the axis slowly for four seconds and compares how far the
   motor was told to go with how far the encoder saw the antenna go. It says whether the
   steps-per-degree value is right (APPLY SCALE stores the corrected one) and whether motor
   and encoder agree about direction (the FLIP buttons fix that). Stall detection is set
   aside during the test and always put back.
6. Jog to north with the coax untwisted and to level, then SET NORTH and SET LEVEL.

`devtools/rotor_check.py` is the bench tool for the same job from a terminal: read-only
unless `--allow-motion` is given, with `--watch` for turning an axis by hand and `--cycle`
/ `--await` for checking that the controller survives reconnects and power cycles.

### Firmware loader

Hertzmes carries a ready-built OpenRotator image in `firmware/prebuilt/`, so building a
rotator needs no Arduino tools. FIRMWARE LOADER (SETUP > ROTATOR when Open Rotator is
chosen, or ROTATOR TOOLS > FIRMWARE) writes it to an ESP32 DevKit over its USB cable.
Nothing is downloaded. It keeps the controller's stored settings unless ERASE CONTROLLER
SETTINGS is chosen, refuses any chip that is not a plain ESP32 before writing anything,
and checks afterwards that the controller answers with the new version. Boards that do
not enter loading mode by themselves are handled: the loader asks you to hold the BOOT
button. The flashing itself is done by the `esptool` package (GPL, installed with the
other requirements). The included image has USB, Bluetooth and WiFi.

### Updating over Bluetooth or WiFi

Once a controller runs 1.2.0 or later, ROTATOR TOOLS > FIRMWARE > UPDATE OVER THIS LINK
sends the included firmware over the connection already in use: Bluetooth, WiFi or USB. No
cable to fetch and no BOOT button. The controller releases its motors, takes the program
in 1024-byte pieces (each one acknowledged before the next is sent), checks the whole of
it against its MD5 and only then restarts into it; a failed, cancelled or interrupted
update leaves the firmware it was running. Stored settings are kept. Roughly a minute over
WiFi, several minutes over Bluetooth, half an hour at the USB link's 9600 baud (use the
loader there). The first load of 1.2.0 has to be by the FIRMWARE LOADER over USB, because
the controller's memory has to be laid out with two program slots (1.9 MB each) first.

The image in `firmware/prebuilt/` must be rebuilt whenever `OpenRotator.ino` changes; a
test fails if the two no longer match. Build with the esp32 core 3.x (3.3.13 was used),
not 4.x: the sketch's step timer uses the 3.x timer calls.

    arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=min_spiffs --output-dir firmware/build firmware/OpenRotator
    python devtools/make_prebuilt.py firmware/build "USB, Bluetooth and WiFi (Ethernet is switched off in this build)" "arduino-cli 1.6.0, esp32:esp32 3.3.13"

`make_prebuilt.py` copies the merged image (without its blank tail) into
`firmware/prebuilt/`, checks it, and writes `manifest.json`. The partition scheme matters:
`min_spiffs` gives the two program slots that updating over a link needs, and keeps the
settings area where it was.

### What has and has not been tried on real hardware

The simulated controller follows the firmware source line by line, and a test checks that
the two still agree. On the real controller (an ESP32 DevKit on a CH340 USB adapter):
position, version, status, settings and unknown-command replies match the simulator; the
USB link survives repeated reconnects with the USB-only build (the build with all three
radio links on went silent on the wired board); the firmware's step generator and enable
logic run. Not yet achieved or tried: a motor actually turning under control, calibration,
MEASURE, and the Ethernet link. Since then: both motors have turned, the loader has
written a real board, and on 5 December 2026 the azimuth axis was driven 60 degrees each
way with its encoder agreeing to a tenth of a degree (which showed the steps-per-degree
setting to be about 124.44 for that build, not the default 26.67; that figure has since
turned out to be wrong, see below). On 6 December 2026 firmware 1.2.0 ran on the finished
rotator over Bluetooth, on battery: the link was quick and never missed an answer, and
elevation went round a whole turn without losing a step (22.0 steps a degree, 1.7 degrees of
backlash, clean up to 30 degrees a second). Both angle sensors, though, read unevenly round
the turn (elevation by up to about 16 degrees, azimuth far worse and losing its magnet for
much of the turn), because the magnets are off centre and too far from the chips; until the
printed parts are revised the sensors cannot be trusted. The azimuth figure of 124.44 steps
a degree was confirmed over four whole turns, but that day azimuth also lost most of its
motion one way round, which is not explained yet. Firmware 1.2.1 was then loaded over
Bluetooth (the first update over a link on a real board: about five minutes), after a
fault was found and put right: the controller's Bluetooth side drops anything past 512
bytes, so pieces are now small there. `devtools/rotor_survey.py` is the test that found
all this (it moves both motors), and its records are in `firmware/bench/`. Not tried on a
board yet: WiFi, joining a router, the name on the network.

### The V2 carrier board (firmware 2.x): GPS, heading, battery

A second rotator board is on the way: carrier board rev C, with MT6701 angle sensors in place of
the AS5600s, a GPS receiver with its pulse a second, a BNO08x heading sensor on the base, an
INA226 battery monitor for a 4S lithium-ion pack, and one RGB status light. It has firmware of
its own, `firmware/OpenRotatorV2/OpenRotatorV2.ino`, version 2.0.0. **That firmware has been
compiled and has never run: the board does not exist yet.** `firmware/OpenRotatorV2/BENCH_TEST.md`
is the list to work through when it arrives, and says which parts are least certain.

The first number of a firmware's version says which board it is for: 1.x is the first build,
2.x the V2 carrier board. Hertzmes keeps a ready-built image for each
(`firmware/prebuilt/` and `firmware/prebuilt_v2/`) and never offers one board the other's: an
update over the link sends the firmware of the board that is connected, and the FIRMWARE LOADER
asks WHICH BOARD before it writes a blank one.

What a V2 controller adds, as Hertzmes sees it:

- **Telemetry.** GS-232 and rotctld carry bearings and nothing else, and nothing is ever sent on
  them unasked. The rest comes as one line of JSON: pushed once a second on TCP port 4534 when the
  link is WiFi, and asked for with `$TLM` on the same link when it is USB or Bluetooth (port 4534
  only exists on WiFi). Either way Hertzmes shows it the same.
- **ROTOR page.** Under the controller's status line, a second line: battery, heading (true, once
  the place is known), GPS, and anything that is wrong.
- **ROTATOR TOOLS > STATUS** (a sixth tab, only for this board): the GPS position and time, the
  heading with roll and pitch and the sensor's own accuracy report, the battery (volts, amps,
  watts, an estimate of the charge left, charging or not), and what is wrong, in words.
  - MY POSITION FROM ITS GPS: the station's position (grid square, map, forms) follows the
    rotator's GPS. Off until you switch it on.
  - STATION CLOCK FROM ITS GPS: the station clock follows the rotator's GPS, counted from its
    pulse a second. Good to a few hundredths of a second over Bluetooth or WiFi; allow a tenth
    over the USB cable, where a line takes half a second to arrive.
  - TRUE NORTH FROM HEADING: the heading sensor reads MAGNETIC north; Hertzmes adds the
    declination for the place and date and offers the result as the true-north correction. Only
    right once the sensor's offset (`hdg_off`) has been set and with the sensor away from the
    motors.
  - SENSOR SCAN: the controller lists what answers on each of its two I2C buses and every
    sensor's reading: the first thing to look at when something is missing.
- **Settings.** The SETTINGS tab lists this board's own: the battery warning (13.6 V) and
  cut-off (12.8 V) with the margin between going in and coming out, which way the current counts
  as charging, the heading sensor's offset and direction, the GPS speed, and the status light's
  brightness and four colours, typed as `#RRGGBB`.
- **A missing sensor does not stop it.** With an angle sensor not answering, that axis runs on its
  step count: jog always works, and a go-to works once SET NORTH / SET LEVEL has said where it is.
  A missing GPS, heading sensor or battery monitor is reported and tried again every few seconds.
  A stall still stops everything until CLEAR FAULT.
- **Status light**: green steady when idle, blue when a program is connected, amber slow flash on
  a low battery, red fast flash when something is wrong.

True north from magnetic uses NOAA's World Magnetic Model (WMM2025, `hertzmes/wmm2025.cof`, public
domain; NOAA NCEI Geomagnetic Modeling Team and British Geological Survey, 2024,
doi:10.25921/aqfd-sd83). It is good until 2030; after that the file needs replacing, and
Hertzmes says so. The arithmetic (`hertzmes/geomag.py`) meets NOAA's published test values.

SETUP > ROTATOR has a link "Simulated V2 controller" for trying all of this with no hardware (its
GPS says it is in London, Kentucky).

The only outside code in that firmware is the SparkFun BNO08x library (MIT; it contains CEVA's
SH-2 driver, Apache 2.0), kept in `firmware/OpenRotatorV2/src/bno08x` with one print removed.
Everything else is read by code in the sketch or by the ESP32 core.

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

Direct mail (the DIRECT links of the MSG page) has an encryption of its own, which needs no
key agreed beforehand: see "Direct mail" below. It too exists only while secured messaging
is switched on here, and it is chosen message by message with the ENCRYPT button of the
window the message is written in, not armed on the SECURE page. If something is armed on
the SECURE page, that is used for a direct message as for anything else.

The encryption is standard AES-256-GCM; direct mail's keys are agreed with X25519 and
HKDF-SHA256. None of it has been independently reviewed or certified for any government or
military use.

## DIGI: tuning the radio for a mode, and working FT8 / FT4 by touch

Choosing a mode on the DIGI page does not move the radio. To put the radio where a mode is worked, **tap the
mode's button a second time**: a window lists the usual frequency of that mode on each band, with the band
the radio is on marked. Tap a band and the radio goes there in upper sideband (its data mode if it has
one). FT8, FT4, JS8, PSK31, RTTY and CW have such a window; SSTV and packet tune from their own panels.
When you change to a mode and the radio is somewhere that mode is not usually worked, a note says so.

**The TX level belongs to the radio.** The TX box at the bottom of the DIGI page sets how loud the sound
sent to the radio is. Radios want very different levels, so the level is kept with the radio that is
connected (in its entry under SETUP > RADIOS) and comes back when that radio is connected again. A radio
that has never had a level set starts from the last level chosen with no radio connected. A QMX or QDX
always gets full level, whatever the box says.

**When the radio cannot send a mode, you are told why.** Some radios cannot make every kind of signal. A QRP
Labs QMX or QDX does not pass sound to its transmitter: it measures the pitch of one tone and makes that
tone itself, at full power. So on such a radio PSK31 and packet are refused, with the reason, before
anything is keyed (PSK31 is made by shaping the signal's strength; packet is for FM radios); Morse as a
tone is refused in favour of the radio's own keyer (put the radio in CW mode: the tuning window does it);
and RTTY, SSTV and ALE, which have not been tried on these radios, are sent with a caution the first
time. Receiving every mode works on any radio.

- The frequencies are the ones in common use (US practice), written from memory, not fetched: check an
  unfamiliar one before relying on it. 60 m is left out.
- Morse is sent here as a tone, so for CW the dial is set the tone's pitch below the calling frequency.
- A radio with no CAT is told the frequency; set it by hand.

In the FT8 / FT4 list:

- The list follows the newest stations. It holds still only while you are scrolled up and have touched it
  in the last 20 seconds.
- **Double tap (or double click) a station** to answer it: the same as selecting it and pressing ANSWER.
  Transmitting starts in the next period that station listens in.
- The closing RR73 or 73 is sent once, the contact goes to the check-and-save window, and TX switches off.
- A station that calls you is answered automatically only while you are calling CQ.

A QRP Labs QMX or QDX is always sent full-scale sound, whatever TX LEVEL says: it makes no power at all
from quieter sound (found on the air in December 2026).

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
- **Winlink** follows wl2k-go (MIT). It is tested against a stand-in server; of the real
  server only the greeting has been seen (2026-11-22: `cms.winlink.org:8772` answers
  `Callsign :`, then `[WL2K-5.0-B2FWIHJM$]`, a `;PQ:` challenge and `CMS>`, which the
  program reads correctly). **The main Winlink servers turn Hertzmes away**: they admit
  only client programs known to Winlink's developers, and answer any other with "Unknown
  client types are not allowed on production servers -- use cms-z.winlink.org". Until
  Hertzmes has been accepted by the Winlink development team, internet mail on the real
  system does not work; the server box on the MSG page can be pointed at Winlink's test
  server (`cms-z.winlink.org:8772`) instead. The last session is kept in `winlink\last_session.txt` in the data folder
  (without the login answer) so a failure can be read afterwards. The password is asked
  for again after any session that did not run to its end. VARA and ARDOP are separate programs that must be installed and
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
| HamQTH.com | Your HamQTH callsign and password | a stand-in server, written from HamQTH's API v2 guide |
| QRZ Logbook | Logbook API key (every action needs a paid QRZ subscription; without one, export ADIF and import it on QRZ's website) | a stand-in server; the request format matches QRZ's Logbook API guide, and the real server answers it (a real key without a subscription is refused) |
| Club Log | Email, application password, callsign, and an API key that Club Log issues on request | a stand-in server only; request format written from memory |
| eQSL | User name, password, optional QTH nickname | a stand-in server, format taken from eQSL's documentation |
| Wavelog / Cloudlog | Site address, API key, station profile number | a stand-in server, format taken from Wavelog's documentation |
| LoTW | Station location name as set up in TQSL (TQSL must be installed); for confirmations, your LoTW website user name and password | stand-ins for TQSL and for LoTW's website, from ARRL's documentation |

None of these has been tried against the real service yet. Keys and passwords are stored in
`secrets.json`, encrypted by Windows for your user account (DPAPI); they are not readable
on another PC or under another login.

## Band plan (LOG page) and your license class

On the LOG page, between the count of contacts and EDIT, the BAND PLAN box lists the bands
from 160 m to 70 cm. Choosing one opens that band as a coloured bar and a list: where
Morse is, where the digital modes are, where speech is, the beacons to keep clear of, and
on VHF and UHF the repeater, simplex and satellite parts. A mark shows where the radio is
now, WHERE TO LOOK names the usual frequencies (FT8, SSTV, calling frequencies), and the
two buttons at the bottom step to the next band up or down. It is for finding your way
with the tuning knob; it does not tune the radio or stop a transmission.

SETUP > STATION has LICENSE CLASS (Novice, Technician, General, Advanced, Amateur Extra).
The band plan shows only what that license may use: the parts it may not are hatched on
the bar and listed as NOT ON THIS LICENSE with the classes that may. Until a class is
chosen everything is shown, as for Amateur Extra, and the window says so.

Where the numbers come from, and their standing:
- What each class may transmit where is the FCC's rules (47 CFR 97.301, 97.305, 97.307) as
  ARRL lists them at arrl.org/frequency-allocations, read 2026-11-23, including the 60 m
  channels and the 15 kHz low-power segment.
- How each band is shared out is the ARRL band plan (arrl.org/band-plan), read the same
  day. It is voluntary. Morse may be sent anywhere a license may transmit at all; "CW"
  means the part kept for it by custom.
- A few lines are common practice that neither page lists, written from memory and marked
  so in the program: the FT8 frequencies, APRS on 144.390, and that the digital modes on
  40 m and 12 m start a little below where the ARRL plan says (7.070 and 24.915).
- United States only. Rules change: check before relying on an edge.

## Fox hunting (MORE > FOX)

For finding a hidden transmitter. It needs a directional antenna on the rotator and
something that measures the signal: an SDR receiver, or a radio whose S-meter the computer
can read.

1. Tune the receiver to the transmitter. Tap MY SPOT, then tap the map where you are (zoom
   in first). A GPS receiver, if one is connected, says where you are by itself; the grid
   square from SETUP is kilometres wide and too rough for this.
2. SWEEP FOR A BEARING turns the antenna once round, measuring every 15 degrees (about a
   minute and a half), and says where the signal was strongest. The readings appear as
   spokes round your place on the map. KEEP IT draws that bearing as a line from where you
   are.
3. Move a good way ACROSS that line, not along it, say where you are again, and sweep
   again. Where the two lines cross is the transmitter: the page gives its position, how
   far and which way it is from you, and how far off the crossing may well be (drawn as a
   circle). More bearings from other places tighten it.

**How the distance is found.** One bearing gives a direction and no distance. Distance
comes from the crossing of bearings taken at different places, and from nothing else that
can be trusted. The doubt given assumes each swept bearing may be ten degrees off; two
lines that cross at a narrow angle are unsure along their length, which is why moving well
to the side matters. When the lines run nearly side by side, or spread apart instead of
meeting (one of them is a reflection), the page says so and gives no position.

A second, rough, figure is given when two sweeps were made one beyond the other along much
the same line: from how much stronger the signal became (in open country, twice the
voltage is half the distance). Hills and buildings upset it badly; it is a check, not a
measurement.

TYPE ONE IN takes a bearing of your own got another way (by ear, or with a compass) with
the place it was taken from. Bearings are from true north, so the rotator has to be
set to true north. The hunt is kept in `foxhunt.json` in the data folder until NEW HUNT.
FIND DIRECTION on the ROTOR page is the same sweep by itself, without the map.

**COLLABORATE: hunting with other people.** The COLLABORATE button under the map takes the
bearings other hunters report, by voice or any other way. For each one, ADD A HUNTER asks:

- WHO: a callsign or a name (left empty it becomes HUNTER 1, HUNTER 2 ...).
- BEARING, and whether it is FROM TRUE NORTH or BY COMPASS. A compass bearing is turned
  into a true one for the place it was taken at (the program's own magnetic model, no
  internet).
- WHERE THEY ARE: latitude and longitude as a phone shows them (`37.1290, -84.0830`), in
  degrees and minutes as a hand-held GPS does (`N37 07.740 W084 04.980`), in degrees,
  minutes and seconds, or a grid locator. Or TAP THE MAP: the window steps aside, you tap
  where they are standing, and it comes back with the place filled in. A place more than
  300 km away is refused, because it nearly always means a forgotten minus sign.
- HOW SURE: the width of the cone, 3, 5 or 10 degrees either side.

Each report is a pin on the map with the hunter's name and a narrow cone along the
bearing, each hunter in a colour of their own; your own bearings get a cone too. A cone
tints the map. **Where the most cones overlap the map is left completely clear**, with a
red edge round it and nothing drawn inside, so the roads and buildings where the fox most
likely is can be read. With three hunters who agree that is the small patch all three
cones cover; if one bearing is off, so that no place has all three, the patches where two
agree are the clear ones. The other hunters' bearings count in the worked-out crossing
like your own. The window also shows your own last bearing in the words to pass back to
the others, true and by compass. CHANGE and DELETE are there for a report that was misheard.

Tested with the simulated rotator and a stand-in receiver: never yet on a real signal.

## Repeaters (MORE > REPEATERS)

With an SDR receiver connected, FIND REPEATERS watches the parts of the bands where
repeaters transmit (2 m and 70 cm, or 10 m to 70 cm). When a carrier comes up it tunes to
it, measures exactly where it is and the sub-audible tone (CTCSS) under the speech, and adds
it to the list with the offset that part of the band uses. Leave it running: a repeater is
only found while it is transmitting, and many send no tone on their output at all (the list
says "no tone" then; NAME lets you put in the one you know). The list is kept between runs.

Without an SDR, a Kenwood TM-V71A can do the search itself. FIND REPEATERS then steps the
radio through every repeater channel of the band it is on (a pass over 2 m takes a few
minutes), and where the radio's squelch opens it stays for a moment and measures the tone
from the radio's sound. Two things it needs: the radio's squelch closed (turned up until the
hiss just stops; with it open every channel looks busy, and the program says so), and the
DATA band (menu 517) on the side the program tunes. It searches the band that side is on:
for the other band, change it on the radio (F, BAND SEL) and start again.

- WRITE TO THE RADIO stores the 2 m and 70 cm ones in a Kenwood TM-V71A's memory channels
  (from the channel you give), each with its shift, offset, tone and a six-letter name.
  Nothing that would transmit outside 144-148 / 430-450 MHz is written.
- SAVE AS A FILE writes `Documents\Hertzmes\repeaters.csv` in the layout the CHIRP
  programming software reads (Baofeng and many others). The MD-390 has to be programmed
  with its own software: copy them in from that file.
- TUNE TO IT puts the connected radio on the repeater's output.

The band segments are the ARRL band plan's; the 70 cm offsets (+5 MHz on 442-445, -5 MHz on
447-450) are the usual ones, from memory. The SDR search has only met a stand-in receiver.
The search with the TM-V71A has stepped the real radio, but no repeater was transmitting
at the time, so no tone has been measured from a real one yet. Writing, reading and
clearing memory channels has been tried on a real TM-V71A (December 2026).

## Programming a radio's memories (MORE > PROGRAM)

PROGRAM is a memory-channel editor in the manner of the CHIRP programming software.

- OPEN FILE reads a CHIRP CSV file, including the files RepeaterBook exports in CHIRP
  layout. Rows that cannot be read are skipped and named.
- The table lists the channels. One marked ! cannot go into the chosen radio (a digital
  repeater, a frequency the radio does not cover, a tone it does not have): tap it to see
  why.
- ADD, EDIT, DELETE, UP and DOWN change the list; FROM REPEATERS brings in what the
  REPEATERS page found by listening. The list is kept between runs.
- With a Kenwood TM-V71A or TM-D710 connected by its PC cable, READ FROM RADIO fetches the
  memories in the range you give, and WRITE TO RADIO first tells you what will happen, then
  stores the channels that fit. It never empties a memory that is not on the list.
- SAVE FILE writes a CHIRP file in `Documents\Hertzmes`, which CHIRP can load for the
  radios Hertzmes cannot program itself (Baofeng, TYT and the rest).

What the TM-V71A does with a channel: names are six characters; a repeater with an odd
split is stored as a shift of its own size (the radio takes no separate transmit
frequency over the cable), which works when the split is a multiple of 50 kHz. Nothing on
this page transmits or retunes the radio.

## Weather balloons

Tune the SDR receiver, in NFM, to a radiosonde (400 to 406 MHz; SCAN finds them). A Vaisala
RS41, the usual kind, is decoded: its serial number, position, height, climb or fall, and
the wind carrying it. It appears on the MAP page (SONDES) with a dashed line to where it
will land:

- once it has burst and is falling, the landing place is worked out by letting it fall
  through the winds it reported on the way up, with its own measured fall speed. In a
  simulated flight this came within about 130 m;
- while it is still climbing only a rough guess can be made (it assumes a burst at 30 km
  and a 6 m/s landing) and it is marked LANDS HERE? with a question mark.

POINT ANTENNA on the MAP page keeps the rotator on it, tilted up to its height. After it
lands it goes on transmitting: the FOX page finds it on the ground. The decoder was written
from rs1729's RS project and reproduces that decoder's published frames exactly, and it
decodes two real off-air recordings from that project; it has not yet heard a balloon
through this program's own receiver. Pressure, temperature and humidity are not decoded,
nor are other makes of sonde.

## Signals: what is this? (MORE > SIGNALS)

This is the signal identification database of the program Artemis (AresValley), which
comes from the Signal Identification Wiki (sigidwiki.com): about five hundred kinds of
signal with their frequencies, bandwidth, modulation, where they are heard, a description
and a waterfall picture. It is not shipped with Hertzmes. GET THE DATABASE fetches it once
(it asks first; a few hundred small public files from GitHub, nothing about you is sent)
into `sigid\` in the data folder, and from then on the page works with no internet.

Type a frequency and a width, or tap FROM SCAN to take the signal chosen on the SCAN page,
or FROM RADIO, or search by words ("radar", "FSK", "time signal"). The list is best fit
first. A signal's waterfall picture is fetched the first time you look at it and kept.
Artemis itself is GPLv3, as Hertzmes is; the database's own licence is not stated in its
repository, which is why it is fetched to your computer rather than included here.

## More station tools

**Point the antenna at something (MAP > POINT ANTENNA).** Choose a station, ship, aircraft
or balloon and the rotator turns to it and follows it, tilted up for things with a height.

**True north and the antenna's pattern (ROTOR > FIND DIRECTION).** After a sweep the window
also says how wide the antenna's beam is and how far down it is off the back and sides.
SET TRUE NORTH takes the real bearing (or the position) of the transmitter just found, and
from the difference corrects every rotator bearing from then on (setting `rotor_north`;
CLEAR removes it). A NOAA weather transmitter whose site you know is a good one to use.

**PACKET TOOLS (APRS > MY APRS).** DIGIPEATER repeats what it hears, for an event or where there
is no permanent digipeater: FILL-IN answers only WIDE1-1; FULL also WIDEn-N. It is off
unless switched on, needs your callsign, never repeats the same packet twice in 30 seconds,
and the MY APRS button reads DIGI ON in red while it runs, because the station then transmits
by itself (only while the map page is showing). SET UP FOR THE SPACE STATION puts the radio on 145.825 MHz FM with ARISS as the
path and says when the next pass is; a packet that comes back by way of the station is
marked. SPEED chooses 1200 or 9600 baud. 9600 (G3RUH) needs the radio's DATA socket set to
9600 and uses the sound card at its full 48 kHz; from an SDR it is decoded while that speed
is chosen. Written from Dire Wolf's source and tested against itself and through this
program's FM receiver; it has not met another 9600-baud station.

**Real Morse from the radio's own keyer (DIGI > CW).** With a QRP Labs QMX or a Yaesu
(FT-891) in CW mode, what you send is keyed by the radio itself, at the speed chosen, not
as a tone through the sound card (which is still what happens in USB or a data mode). The
QMX command is from its CAT manual. The FT-891's (load text memory 1, then play it) follows
its CAT book and, for which "play" number it is, Hamlib from memory: not yet tried on the
radio. Texts are limited to 78 (QMX) and 50 (FT-891) characters at a time.

**Transmit audio set by itself (Yaesu FT-891).** While a sound-card mode transmits, the
radio's ALC meter is read over CAT. If the ALC was working, the transmit level is stepped
down for the next transmission; if it never moved, the level is stepped up until it just
does, and then held under that. A high SWR reading raises a warning. Setting
`tx_auto_level` (on). The meters' scale has not been checked against the radio's own.

**TYT MD-390 / MD-380 as an FM radio.** In analog FM, on a Digirig or Digirig Lite with the
two-pin cable (the same plug as a Baofeng), it works like any radio with no CAT: maker TYT, model
"MD-390 / MD-380 in analog FM" (on a Lite with PTT METHOD "Digirig Lite pin"). Its DMR speech cannot be decoded (the voice coder is
proprietary).

## HamQTH: who is that, and a copy of the log

Data provided by HamQTH.com. HamQTH is a free callbook and logbook; all it asks of programs
that use it is to say so, and of operators to register at hamqth.com and keep their own
entry up to date, because the callbook is only as good as the entries in it.

Enter your HamQTH callsign and password once under LOG > ACCOUNTS > HamQTH.com (TEST checks
them, SAVE keeps them). Three switches there, all offered as on:

- **LOOK UP CALLSIGNS.** Tap a station and Hertzmes asks HamQTH who it is:
  - FT8 / FT4: tap a decode; the panel beside the list says who sent it.
  - JS8: tap a station; a line naming it is added to the list.
  - GRID: tap a station in the roster or on the map; a third line appears under the map.
  - LOG: type a callsign (or select a contact) and press LOOK UP.
  Tapping that line opens the full entry: name, QTH, country, zones, state and county,
  IOTA, locator with distance and bearing, how the station QSLs, and its postal address
  if it shows one. An answer is remembered for a day, so a station is asked about once.
- **Filling in the log.** When the check-and-save window opens for a new contact it looks
  the station up and fills in NAME, QTH, COUNTRY and GRID, and carries the zones, state,
  county, IOTA and QSL route along with the contact (they are saved, exported in ADIF and
  sent with uploads). It never overwrites what you typed or what was heard on the air: a
  locator received from the station stays, and the callbook's only fills a gap or adds
  the last two letters. LOOK UP in that window asks again, for a corrected callsign.
  Nothing is stored until you press SAVE.
- **UPLOADS ON** with **SEND EACH QSO WHEN LOGGED**: every contact you save goes to your
  log on HamQTH straight away. If HamQTH cannot be reached the contact waits (the LOG
  page counts those) and UPLOAD sends it later. A contact you correct here replaces the
  one on HamQTH while the program is still running; after a restart a correction is
  added as a new record instead. Deleting a contact here does not delete it there.

What leaves this computer: your HamQTH callsign and password (to HamQTH's login, in the
body of the request, never in a web address), each callsign you look up, and the contacts
you save. A wrong password is sent once, not over and over: HamQTH locks a login out after
several. Lookups happen only when you tap, log or press LOOK UP, never for every station
heard.

Written from HamQTH's API v2 guide and tested against a stand-in server built from it. On
2026-11-22 the operator reported that the connection with a real account worked.

## Logbook of The World (ARRL)

LoTW is not a callbook, so it does three other things. All are set up under LOG > ACCOUNTS
> LoTW.

- **Uploading.** LoTW accepts only logs signed by ARRL's TQSL program with your callsign
  certificate, so TQSL must be installed and working first (it was not on the computer
  this was written on). Enter the name of your station location as TQSL knows it, and the
  certificate password if it has one; with UPLOADS ON and SEND EACH QSO WHEN LOGGED, each
  contact you save is handed to TQSL to sign and upload. The LOG page shows `LoTW` beside
  a contact that has gone.
- **Confirmations.** Enter your LoTW website user name and password. Hertzmes then asks
  LoTW which of your contacts the other station has confirmed: once a day when you open
  the LOG page, and whenever you press GET CONFIRMATIONS. Each time it asks only for
  what is new since the last answer. A confirmed contact shows `LoTW=QSL` on the LOG
  page, and the AWARDS window on the GRID page counts confirmed squares, countries, zones,
  continents and states beside the worked ones. What LoTW knows about the other station
  (state, county, zones, locator) is added to the contact where your log had nothing;
  it never replaces what is there. A confirmation is matched to a contact by callsign,
  band and a start time within half an hour, as LoTW itself does. Confirmations of
  contacts that are not in this log (uploaded from another program) are counted and left.
- **Does this station use LoTW?** GET LoTW USER LIST downloads ARRL's public list of
  every LoTW user and the day each last uploaded (about 5 MB, no login; refreshed weekly
  at start-up once LoTW is set up). After that the check-and-save window, the station
  card, the FT8 panel and the GRID page say of a station "LoTW user, uploaded 3 days
  ago", "LoTW user, but no upload since 2019", or "not a LoTW user": worth knowing before
  you chase a contact for an award.

What leaves this computer: your LoTW user name and website password, to lotw.arrl.org
only, each time confirmations are asked for. ARRL's interface takes them in the web address
of the request (over HTTPS); that is how LoTW is built, not a choice made here. The user
list needs no login. Uploads are TQSL's own business with ARRL.

Written from ARRL's developer pages (the confirmations query, the user list, the TQSL
command line) and tested against stand-ins built from them. On 2026-11-22 the operator
reported that the connection to LoTW with a real account worked (as did HamQTH and eQSL).
Uploading through a real TQSL has still not been tried.

## Nicknames

A name is easier to remember than a callsign, so any station can be given a nickname of
your own: "Bob" for K1ABC.

- **Giving one.** Tap a station on the FT8, JS8 or GRID screen and then the line that
  describes it (or press LOOK UP on the LOG page): the station card has a NICKNAME button.
  If HamQTH knows the station, its own nickname or first name is offered as a start.
  LOG > NICKNAMES lists them all, to add, change and remove.
- **Where it shows.** Beside the callsign in the log table, the station card, the
  check-and-save window, the line under the GRID map and Winlink mail; in place of the
  callsign in the GRID roster and on the JS8 TO button; and as `[Bob]` after an FT8 or
  JS8 line that names the sender (the decoded text itself is never altered).
- **Typing one.** Wherever a callsign is asked for (the LOG page, the check-and-save
  window, the address of a Winlink message) the nickname can be typed instead and
  becomes the callsign.

A nickname is never transmitted and never stored in the log: what goes on the air, into
the log and to the online logbooks is always the callsign. One nickname belongs to one
callsign, K1ABC/P counts as K1ABC, and a nickname may not look like a callsign (typing it
could then mean either). They are kept in `nicknames.json` in the data folder.

## Contacts: the address book (MORE > CONTACTS)

CONTACTS is your address book: name, callsign, phone number, e-mail address and notes for
each person, kept on this computer only (`contacts.json` in the data folder) and never
transmitted. Tick groups such as FAMILY, TAC GROUP or EMERGENCY on a contact, or type a new
group's name in the contact window; GROUPS on the page makes, renames and deletes groups, and
deleting a group never deletes the people in it. SEARCH finds by name, callsign, number or
address.

In TEXT A PHONE (APRS > MESSAGES) and in a new mail message on the MSG page, the CONTACTS
button fills the number or address from the book: one person, or everyone in a group. A text
to a group goes to each member as a message of its own, one after another; a mail message to a
group gets every member's address (for direct mail: every member's callsign). Members without
the detail needed are left out and the window says how many. Names given to phone numbers
before the address book existed are carried over.

## Mail gateway: your own radio-to-e-mail bridge

Winlink's servers do not admit Hertzmes (see Digital modes below), so Hertzmes can be its
own gateway. One copy runs at home, on a computer with internet: that is the **gateway**.
The copy in the field hands it mail by radio; the gateway sends it on as ordinary e-mail
through **your own mail account**, collects the answers from that account, and holds them
until the field station next asks. Nobody else's network is involved, and its reach is
wherever your field radio can reach your home station.

**Setting up the gateway (SETUP > GATEWAY, at home).**
1. MAIL ACCOUNT: the e-mail address the gateway uses and its password. For Gmail, Yahoo,
   iCloud and some others the two server boxes can stay empty, and the password must be
   an "app password" made on the provider's website. TEST ACCOUNT tries the login without
   sending anything.
2. STATIONS: the callsigns that may use the gateway, and the station password they must
   give. Optionally, e-mail addresses that may write in without having been written to.
3. Choose what it answers, and switch MAIL GATEWAY on. It stays on across restarts.

**The three ways in.**

| Link | In the field | Notes |
| --- | --- | --- |
| Internet | MSG page, INTERNET link, the gateway's address in the server box (`127.0.0.1:8772` on the same computer) | For trying it out, and for any network path you have (a LAN, a mesh). THIS NETWORK must be chosen at the gateway for anything but the same computer |
| VARA / ARDOP | MSG page, RADIO link, the gateway's callsign with `-10` (K1ABC-10) | Full messages with attachments. The modem program must be running at both ends. Not yet tried against the real modems |
| JS8 | DIGI > JS8 > INBOX > E-MAIL and GET MAIL | No modem program at all, works at low power; a line or two of capitals. The gateway must sit on the JS8 screen with AUTO REPLY on |

The MSG page asks for a password when it connects: give the station password. A field
station with the same callsign as the gateway uses the callsign with `/P` (SETUP >
STATION) so that JS8 can tell the two apart; the gateway treats K1ABC, K1ABC/P and
K1ABC-7 as the same station.

**By JS8** the request is an ordinary JS8 message, `K1ABC MSG EMAIL bob@example.com
RUNNING LATE BACK AT 5`, which E-MAIL writes for you; the gateway acknowledges it and
sends the e-mail. An answer is held the JS8 way (its first 160 characters), and GET MAIL
asks for it and for any more, one after another. The whole answer also waits at the
gateway for the next time the station connects with a faster link.

**What the gateway will and will not do.**
- Only the listed callsigns get in, and only with the password. The password is asked as
  a challenge and never travels; that is identification, the mail itself is in clear.
- A station can only hand over mail written under its own callsign.
- E-mail goes on the air only when it is an answer to a message one of your stations
  sent through the gateway, or comes from an address you listed under STATIONS (those
  may write at any time; their mail goes to the first station listed). Everything else,
  automatic replies, and mail your provider marks as forged, is left alone and named in
  the gateway's list of events. The account can therefore be one you also use for
  ordinary mail, though an account of its own is tidier.
- The mail account's inbox is only read, never changed, and only mail that arrives after
  the gateway first looked is considered.
- What goes on the air is cut down: the text only, without the quoted copy of your own
  message, at most 6,000 characters; attachments are named, not carried. Mail from the
  field carries its attachments out.
- Every e-mail ends with two lines saying it came by amateur radio, that an answer
  travels by radio, and that radio can be heard by anyone.
- Mail that cannot be delivered comes back to the station as a short note.
- A refused mail login is not tried again until the account is changed or TEST ACCOUNT
  is pressed (repeated failures lock accounts).

You are the control operator of the gateway and responsible for what it transmits,
including e-mail from other people. In the United States an unattended station that
answers calls on HF is limited in where and how it may do so (47 CFR 97.221), and
messages for third parties have their own rules (97.115); VHF and UHF are simpler.

Mail waiting, sent and held is kept in `gateway\` in the data folder, with the last
session in `gateway\last_session.txt`. Tested against stand-in mail servers and a
stand-in modem; **no real mail account, VARA, ARDOP or radio has been used with it yet.**

## Forms (MSG > FORMS and MSG > CREATE FORM)

Winlink's forms (ICS 213 and some 150 others), forms brought in from elsewhere, and forms you make
yourself. Not yet tried against Winlink Express or Pat: what is sent was written to match Pat's
source (github.com/la5nta/pat, internal/forms, read 2026-12-05) and is tested against all 155 of
the standard forms, but no other program has read one of these messages yet.

**How a form travels.** Exactly as Winlink Express sends it: an ordinary message whose text is
written from the form's fields, with one attached file, `RMS_Express_Form_<viewer page>.xml`,
that holds every field. A station that has the same form shows it filled in; any other station
reads the text. So a form is sent over whichever link is chosen at the bottom of the MSG page
(Winlink, your own gateway, or radio to radio), like any other message.

**FORMS.** The tab to the right of SENT lists every form on this computer: MY FORMS first, then
the standard forms by their folders. The box above the list chooses a group; the search box finds
by name. The right side says what the form is and shows the message it writes.
- USE FORM fills it in. A form you made is filled in in a window of Hertzmes. A standard form is
  a web page with script in it, so it opens in your web browser, as it does in Winlink Express:
  fill it in there and press its Submit button, and it comes back to Hertzmes by itself. The page
  is handed to the browser by this computer (address 127.0.0.1) and goes nowhere else: no internet
  is needed. Then the message window opens with the address, subject and text in place and the
  form's data attached; PUT IN OUTBOX, then SEND / RECEIVE.
- ADD FORM brings a form in from a file: choose its template (the `.txt` file) and it is copied
  into MY FORMS with the pages it names.
- EDIT FORM: a form made here goes back to CREATE FORM. For any other form the address, subject
  and message text can be changed; a standard form is left as it is and your version is kept in
  MY FORMS.
- DELETE FORM removes one of MY FORMS from the disk. A standard form is hidden from the list and
  not deleted: HIDDEN FORMS, at the bottom of the groups, has SHOW AGAIN.
- A message that carries a form shows VIEW FORM: the form, filled in, in the browser. If the form's
  page is not on this computer its fields are listed instead. REPLY on such a message offers the
  form's own reply form when it has one (ICS 213 does).

**CREATE FORM.** Four steps on one screen: 1 name the form (and, if you like, who it usually goes
to); 2 tap what the next line should be (SHORT TEXT, LONG TEXT, CHOICE, YES / NO, DATE + TIME,
NUMBER, or a HEADING); 3 type the words for that line (for a CHOICE, its choices with ; between
them; IN SUBJECT adds that answer to the message's subject); 4 SAVE FORM. UP, DOWN and REMOVE
rearrange the lines. TRY IT shows the form as it will be filled in and then the message it writes,
without saving or sending anything. A saved form is three ordinary Winlink files in the data folder
under `forms\My Forms` (template, the page to fill in, the page that shows it), so it can be copied
to another station, or into Winlink Express's own templates folder, and used there.

**The standard forms** are used when their folder, `Standard_Forms` (Winlink's download, with
`Standard_Forms_Version.dat` in it), is beside the program or in the data folder under `forms`.
They are Winlink's, not part of Hertzmes; nothing is fetched by the program.

**Things to know.**
- If the text is being encrypted (secured messaging), the form's data file is left out: attached
  files are never encrypted, and it holds the same words. The other station reads the text.
- A text a message brings never becomes part of the page that shows it (it is shown as text), and
  an attached form file that defines things of its own is refused.
- Position in a form: the GPS receiver's when it has one; otherwise the middle of your grid square,
  and the form is told it is from the grid square.
- The running number some forms put in their subject is counted per computer and written as three
  digits (my choice; Winlink Express has a setting for it).
- Tests `tests/test_forms.py`, screen check `47`.

## Radio to radio: mail with no internet and no gateway

On the MSG page the link box at the bottom has three RADIO TO RADIO choices. Each reaches another
station and nothing else: the two stations hand over what they hold for each other and the
contact ends.
- **RADIO TO RADIO: PACKET** needs no other program. It is 1200-baud packet (AX.25 connected
  mode, what a packet TNC does) through this program's own modem and the radio on the RIG page:
  any FM radio with its sound and keying connected, both stations on the same simplex frequency
  in FM. Put the other station's callsign in the box and tap SEND / RECEIVE. A short message
  takes about half a minute.
- **RADIO TO RADIO: VARA** and **ARDOP** do the same through those modem programs, which must be
  running beside Hertzmes.
- To be there when another station calls: KEYS > ANSWERING: ON, and choose RADIO: PACKET (BUILT
  IN). The radio's sound then runs whatever page is showing.

It is the direct mail described below (its own mailbox, keys kept at first contact), over a radio.
**Another Winlink program** on the far end (Winlink Express or Pat in peer-to-peer mode, with a
packet TNC) says nothing about keys: it is worked as plain Winlink peer-to-peer, in clear, and
only when no key is kept for that callsign.

Built and tested with two stations in one computer, every frame through the modem sound both
ways (`tests/test_ax25link.py`, screen check `48`). **Never tried on the air, and never against a
real TNC or another Winlink program.** The link rules were written from memory of the AX.25
specifications. Setting `packet_txdelay_ms` (400) is how long the transmitter is keyed before a
frame starts; raise it if the other station misses the beginnings.

## Direct mail: station to station, with exchanged keys

Mail that goes straight from one Hertzmes station to another, stored until the other station
is reached. It works the way Winlink does between a station and a gateway, without the
gateway and without anybody else's network. Not yet tried between two real computers or over
a real modem: everything below was tested with two copies of the program's own code talking
over 127.0.0.1 or a pretend modem (`tests/test_direct.py`, screen check `38`).

**Using it.** On the MSG page choose one of these links: RADIO TO RADIO: PACKET, RADIO TO RADIO:
VARA, RADIO TO RADIO: ARDOP or DIRECT: INTERNET. The page then shows the direct mailbox, which is
separate from the Winlink one.
NEW writes a message to a callsign (several callsigns: one copy each). It waits in the outbox.
Put the station's callsign in the box beside the link (for the internet link its address too,
as in `W1AW@192.168.1.20:8774`) and tap SEND / RECEIVE: this station calls that one, and in
the one contact both hand over what they hold for each other. Nothing is retried by itself: a
call goes out when you tap the button.

**Being called.** KEYS > ANSWERING: ON makes this station answer other stations' direct-mail
calls: on the internet link (this computer only, or your network, port 8774) and, if chosen,
through a VARA or ARDOP modem, where it answers to the station's own callsign and keys the
radio through the program like every other transmission. It is off until you switch it on.
If the mail gateway has the same modem, the gateway keeps it. A station only takes mail
written by the station that is calling and addressed to itself.

**The keys.** Every station has one Diffie-Hellman key pair (X25519), made the first time
direct mail is used. The private half stays on this computer, in the secrets file that
Windows encrypts for your login. At the FIRST contact between two stations each sends the
other its public half, and both keep them. At later contacts only a short fingerprint is
named and the keys are not sent again. From its own private half and the other's public
half, each station works out the same secret, which nobody listening can. It is used for two
things:

- *Proof.* A station whose key is already kept has to show, at every contact, that it still
  holds the private half before any mail is handed to it. So somebody else using its
  callsign gets nothing. This hides nothing: it is authentication.
- *Encryption*, only when secured messaging is switched on in SETUP > SECURITY. The window
  for a new direct message then has an ENCRYPT button, on to begin with, and says so; the
  text is sealed with the key shared with that station (the same FDX form the SECURE page
  uses; addresses and subject stay in clear), and ENCRYPT can be put off for one message.
  A message cannot be sealed for a station not met yet: make a first contact, which
  exchanges the keys, and write it then. With secured messaging off there is no ENCRYPT
  button and everything goes in clear, keys or no keys. See "Encryption and the rules".

**What the first contact cannot know** is whether the station that answered is the one you
meant: whoever is first under a callsign has its key kept. So every key has a fingerprint
(sixteen characters, shown under KEYS and in the session log at a first contact). Read it
to the other operator by voice, then mark the station CHECKED. A kept key is never replaced:
a station that turns up with a different one is turned away, and one that answers with a
different one is not given anything, until you FORGET the old key under KEYS. After a
reinstall, or with a secrets file made under another Windows login, a station has a new key
and the stations that knew it have to FORGET the old one.

Limits worth knowing: the shared secret comes from the two long-term keys, so if a private
key is ever taken, mail sealed with it earlier can be read; the proof is one way (the
caller proves itself to the station it calls); and a message addressed to two callsigns at
once is not offered to either, which is why NEW makes one copy for each.

## Time

The station clock is the PC clock plus a correction; Hertzmes never changes the Windows
clock itself. SETUP > TIME chooses where the correction comes from, and the status strip
shows the source next to the time (PC, NTP, GPS, SIG, MAN):

- COMPUTER CLOCK: no correction. Right when Windows is syncing over the internet.
- INTERNET TIME: asks public time servers and takes the middle answer.
- GPS: reads a serial or USB GPS receiver (NMEA). Time is used only once the receiver has
  a fix. Typically within a few tenths of a second, which is enough for FT8 and JS8.
  USE GPS GRID sets the station locator from the same fix.
  GPS SOURCE chooses where the receiver is read from: SERIAL PORT (the program opens the
  port itself, as always on Windows), GPSD SERVICE (on a Linux computer where the gpsd
  service owns the receiver: the program asks gpsd at GPSD ADDRESS, normally
  127.0.0.1:2947, and opens no serial port), or AUTOMATIC (gpsd if one answers when the GPS
  is started, otherwise the serial port; the choice on Linux until you change it). From
  gpsd the line under the buttons also shows the kind of fix, the satellites and the HDOP.
  If gpsd is not running, stops or goes quiet, the position is dropped and the program
  keeps trying by itself. Tried only against a pretend gpsd, never a real one.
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
- **AWARDS** adds up the logbook: grid squares, DXCC entities, CQ zones, ITU zones,
  continents and US states, in total and band by band, and which continents and CQ zones
  are still to work. Once LoTW is set up (see Logbook of The World below) a second table
  counts the same things for the contacts LoTW has *confirmed*. Zones and states come
  from what HamQTH or a LoTW confirmation said about the station itself when there is
  such a thing; otherwise the zone is the country's one usual zone (the whole United
  States counts as CQ zone 5) and the state is not known. The totals are a guide, not
  an award application: for that, use LoTW's own award pages.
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
compared with GridTracker: reporting your own decodes to PSK Reporter, and its chat.

## SSTV

DIGI > SSTV sends and receives pictures in Robot 36, Martin M1/M2, Scottie S1/S2 and PD90 / PD120 / PD180.
Reception starts by itself and saves each finished picture to `Documents\Hertzmes\sstv`.

**The mode is found for you.** Every SSTV transmission begins with a short header that names its mode:
Hertzmes reads it and receives in that mode. If the header was missed (you tuned in late, or it was lost in
noise), the mode is recognised from the picture itself: each mode has its own line length, and after five
lines in step Hertzmes names the mode and receives from there on (a note says the start was missed; the top
of the picture is lost, about one to four seconds of it depending on the mode). Either way both mode boxes
on the panel change to the mode being received, so an answer goes out in the mode the other station used.
START RX NOW with a mode chosen by hand is still there for a signal too weak to be recognised.

**Tuning.** AUTO TUNE puts the radio on the usual SSTV frequency for the band it is on (or
the nearest band that has one), in the right mode. FREQUENCIES lists them all to choose
from, and has a box for a frequency of your own for a special event (it is remembered):

| Band | Frequency | Mode |
|---|---|---|
| 80 m | 3.845 MHz | LSB |
| 40 m | 7.171 MHz | LSB |
| 20 m | 14.230 MHz | USB |
| 15 m | 21.340 MHz | USB |
| 10 m | 28.680 MHz | USB |
| 6 m | 50.680 MHz | USB |
| 2 m | 145.500 MHz | FM |
| ISS | 145.800 MHz | FM (mode PD120, during ARISS events) |

80 m to 10 m are the SSTV frequencies in the ARRL band plan (arrl.org/band-plan, read
2026-11-23). 6 m and 2 m are not in that plan: they are the ones usually quoted, written
from memory. On a radio with a separate data mode the sideband's data mode is chosen
(DATA-U rather than USB), so that the radio transmits the sound card and not its
microphone. An FM-only radio is sent only to the FM frequencies; the space station's is
never chosen by AUTO TUNE. A radio with no CAT is not moved: the message says where to
put it.

To send, LOAD PICTURE takes any image file. It is resampled to exactly what the chosen mode
carries (320x240 or 320x256), which is all an analogue SSTV mode can send: a larger file
would not add detail and there is no smaller size to choose. Air time is set by the mode
alone: Robot 36 takes 37 s, Martin M2 59 s, Scottie S2 72 s, Scottie S1 111 s, Martin M1
115 s. CALLSIGN ON PICTURE draws your callsign across the top. FILL FRAME crops to fill the
picture; WHOLE PICTURE keeps everything and adds black bars.

The receiver decodes pictures made by PySSTV, an unrelated encoder (one is in
`tests/data/sstv`), and copes with mistuning and sound-card clock error. It has not yet
been tried on off-air recordings or against MMSSTV.

## Added on 8 and 9 December 2026

Fourteen things the operator chose from a list. All of them were built and tested against stand-ins and
the simulated radio. NONE has met a real radio, a real signal, a real rotator or the real services yet;
each part says what was checked against something real.

MORE now has seventeen tiles in three columns.

**WSPR (MORE > WSPR).** Weak-signal beacon spots on a world map. RECEIVE decodes each two-minute slot
from the radio's sound and lists what was heard; BEACON sends your callsign, grid and power in a share
of the slots (it transmits: off at every start). BAND tunes a CAT radio to the WSPR frequency. Spots are
dots, your station a red diamond; LINES draws the path of each spot, coloured by band; filter by time
(15 minutes to 24 hours) and by band; tap a station for details. OPTIONS can fetch a band's activity and
who hears you from wspr.live: both are off until switched on, and the second sends your callsign. WSPR
needs the clock right to a second. The decoder (`hertzmes/wspr.py`) is written from WSJT-X's `wsprd`; in
simulated noise it decodes down to about -28 dB. Spots heard here are not uploaded to WSPRnet.

**SPOTS (MORE > SPOTS) and the band map.** Stations other operators report on the DX cluster, and parks
on the air from POTA. Both are off until switched on; the cluster notice says what is sent: your
callsign, to the node named. Filter by band, kind, age or NEEDED (a country or band you have not
logged). TUNE moves the radio and sets the mode; STATION opens the card; LOG IT opens the log window
filled in. ALERT announces new countries. On the RIG page the same spots sit as labels on the waterfall:
tap one to tune. SOTA summits are not read: their service requires its approval first. No log-in to a
real cluster node has been made yet.

**CONTEST (MORE > CONTEST).** Contests and park or summit outings. EVENT starts one: a general contest
(report and serial number), Field Day style, state QSO party, DX contest, a POTA or SOTA activation, or
hunting. Type the callsign and what you are given; the big line says DUPE, WORKED ON ANOTHER BAND or NEW
as you type. Enter or LOG IT saves the contact straight to the log, with no second window (the form is
the check: the one place the confirm popup is not used); a duplicate needs a second press. Space or Tab
moves between boxes, Esc wipes. F1 to F8 (keys or buttons) send editable Morse messages when the mode is
CW. EXPORT writes a Cabrillo file, ADIF, and for POTA one file per park per UTC day, into
Documents\Hertzmes. The score is a simple count, not the sponsor's rules, and the file layouts are from
memory: no sponsor's checker has seen one.

**ALE (MORE > ALE).** Finds the channel that works. Hertzmes sends and reads second-generation ALE
(MIL-STD-188-141) with the sound card. Keep a list of channels, press SCAN, and every station heard is
kept with how well it was heard. CALL picks the channel a station was last heard best on; SOUND
announces you; SEND TEXT sends a short message once linked. ANSWER CALLS is off at every start. The
waveform was checked against the standard and it decodes a real recording without error; it has not yet
met a real ALE radio on the air, and its timing against hardware radios is not known.

**TERRAIN (MORE > TERRAIN).** Whether hills stand between two stations. GET TERRAIN fetches elevation
squares for 100, 200 or 400 km round you or a tapped place, only when you tap and confirm (about 10 MB a
square to fetch, 1.4 MB kept: 400 km is some 680 MB); after that it works offline. Tap two places for a
path profile: ground, the earth's curve, the sight line and the Fresnel zone for the radio's frequency,
with a plain verdict. COVERAGE tints the ground an antenna at A can see. It is line of sight and Fresnel
clearance only: trees, buildings, reflections and ducting are not counted.

**Streets (MAP > STREETS).** The map that comes with Hertzmes stops at highways. STREETS fetches the
streets inside towns, with their names, one county at a time from the US Census Bureau's public road
files: GET THE COUNTIES ROUND ME (25, 50 or 100 km) or a whole state. It first says how many counties and
megabytes and asks; nothing is fetched otherwise. Kentucky is about 100 MB to fetch and 20 MB kept.
Afterwards no internet is needed: zoom in three steps past the old closest view on any map page to see
streets with names written along them. United States only.

**PLAN (MORE > PLAN).** Your comm plan (PACE): windows such as MORNING NET, each with a start time
(every day, chosen weekdays or one date, in local time or UTC), a length, and PRIMARY, ALTERNATE,
CONTINGENCY and EMERGENCY lines: a frequency and mode, or just a note. Hertzmes reminds you before each
window and at its start on any page, shows what is on or next with a countdown, and tunes the radio when
you tap P, A, C or E. AUTO TUNE puts it on PRIMARY at the start; it never transmits. EXPORT writes the
plan as a table.

**NET (MORE > NET).** Runs a net: START NET, type a callsign and ENTER (add MOBILE, SHORT, TRAFFIC
PRIORITY or a remark) or tap the roll call, LOG LINE, CHECK OUT, END NET. ICS-309 writes the
communications log, with that period's mail and APRS messages, as a printable page, text and CSV, or
sends it as mail. The form's layout is from memory.

**Moon and Sun (SAT page).** MOON and SUN head the SAT page's list and need no elements or internet.
Choosing one shows its bearing and height, its next rises and sets, and the sky picture; ROTOR TRACK
follows it and turns to the rise bearing beforehand. For the Moon the page adds distance, the delay and
Doppler shift of your own echo, and how many dB worse the path is than at its closest. MY FREQUENCIES and
DOPPLER work for the Moon. Positions agree with JPL Horizons to about 0.01 degrees.

**COLLABORATE over the air, and SPEAK (MORE > FOX).** Agree a talk frequency with the other hunters and
type it into COLLABORATE. SEND MINE transmits your last bearing as one short packet: the radio goes to
the talk frequency, sends, and returns to the fox. Other hunters' Hertzmes shows it as a pin and cone
marked ON AIR; theirs appear on your map the same way. SEND EACH BEARING I TAKE does it by itself (off at
every start). TAKE IN REPORTS HEARD can be switched off. With encryption armed a report that cannot fit
one packet is not sent at all. SPEAK, beside the map buttons, says the signal level while you swing a
hand-held antenna, the bearing of a sweep, the distance to the fox and incoming reports, in Windows' own
voice on the computer's speaker, never the radio's.

**IMPORT A LOG (LOG > IMPORT / EXPORT).** IMPORT A LOG FILE reads an ADIF file from any logging program,
shows what it would add, skip and confirm, and saves nothing until you press IMPORT. Imported contacts
are not sent to your online logbooks unless you tick OFFER THESE FOR UPLOAD.

**BACKUP / RESTORE (SETUP > STATION).** BACK UP NOW writes your log, radios, settings, keys and mail to
one dated file; give a passphrase (8 characters or more) to include your passwords, which are otherwise
left out. RESTORE FROM A BACKUP checks a file, shows what it replaces, and puts it in place at the next
start, keeping the old data beside it in a `before-restore` folder. This is the way to move to another
computer. Downloads (terrain, streets, the signal database) are not in a backup.

**KNOB AND FOOT SWITCH (SETUP > STATION).** For USB dials and pedals that act as keyboards (not
PowerMate or Shuttle). LEARN the four keys (right, left, press, pedal), then switch it ON. A click tunes
by the step, a press changes the step, the pedal transmits while held and is let go if the window loses
focus. Learned keys do nothing else in Hertzmes; choose F13 to F24 if you can. Volume keys are kept from
Windows while it is on.

## Icon and start-up picture

The program's icon is the gold winged helmet (`hertzmes/art/icon.png`, and `hertzmes/art/hertzmes.ico` for
Windows with every size from 16 to 256 px; the small sizes show the helmet alone, because the lettering cannot
be read that small). `packaging/hertzmes.desktop` is the menu entry for Linux. They are ready for the installer;
until there is one, the running program already shows the icon on its window and in the task bar.

While the program starts it shows one of twenty-four pictures for about two seconds (longer if the start takes
longer). Each start shows the next picture in turn. A tap or a key closes it early. To switch it off, set
`"splash": false` in `settings.json`.

The pictures and the icon are made from the artwork in `art/` by `devtools/make_art.py`; run it again if the
artwork changes.

## Licence

Hertzmes is distributed under the GNU General Public License version 3 (see `LICENSE`),
because the JS8 support in `hertzmes/js8` is derived from JS8Call, which is GPLv3. If you
give the program to anyone, you must make the source available to them under the same
licence. Other third-party material: FT8/FT4 tables and test recordings from ft8_lib
(MIT), Winlink protocol code ported from wl2k-go (MIT), the propagation model ported from
David L. Mills's minimuf 3.5 (permissive licence, reproduced in `hertzmes/prop.py`), the
map outline from Natural Earth (public domain), and the country file `cty.dat` by Jim
Reisert AD1C (country-files.com), included unchanged as it is with WSJT-X and most
logging programs. Callbook data is provided by HamQTH.com at the time of each lookup;
none of it is stored in this folder.

## Audio

Each radio preset names the sound devices that carry its receive and transmit audio
(SETUP > RADIOS). Audio runs only while the DIGI page is open. With the SIMULATOR preset
the page shows a built-in band and loops your own transmissions back onto the waterfall.
In SSTV a simulated station sends a Robot 36 picture, then a Martin M2 one, and repeats.
In JS8, W9XYZ now and then sends you a MSG, which lands in the INBOX.
In FT8/FT4 the simulated stations keep real UTC timing: K1ABC calls CQ and completes a
contact when answered, and W9XYZ answers your CQ.
