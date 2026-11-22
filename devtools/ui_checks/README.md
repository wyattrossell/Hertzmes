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

No screen check touches a real radio. Checks of a connected radio are done by hand with
`devtools/cat_check.py` (never keys).
