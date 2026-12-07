# Open Rotator V2 (carrier board rev C): bench test, firmware 2.0.0

Firmware 2.0.0 was written on 2026-12-06, before the board existed. **It compiles. Nothing in
it has run on hardware.** This is the list to work through when the board arrives. Do it in
order: each step proves one thing, and a later step leans on the earlier ones.

You need: the board, a USB cable, a terminal at 9600 baud (the Arduino IDE's Serial Monitor
with "Carriage return" line ending will do, or `devtools\rotor_check.py COM? --send "$SCAN"`),
and Hertzmes. Type the commands shown; every answer is one or a few lines.

## What is unproven, plainly

Everything, but these are the parts most likely to need a change:

| Part | Why it is uncertain |
|---|---|
| MT6701 angle registers | From memory (0x03 = bits 13..6, 0x04 top six bits = bits 5..0). The data sheet PDF could not be opened here. Step 3 shows at once if it is wrong. |
| MT6701 in I2C mode | The chip has an I2C / SSI mode pin. If the board ties it for SSI, the encoders will not answer at 0x06. |
| IMU heading direction and offset | Which way the IMU sits on the base is not known. `hdg_dir` and `hdg_off` are settings for that: step 6. |
| IMU on the shared bus | The BNO08x stretches the I2C clock; it shares bus 0 with the azimuth encoder. Watch for azimuth encoder drop-outs while the IMU runs (step 6). |
| IMU interrupt pin | GPIO 35 has no pull-up. The firmware relies on the IMU driving the line both ways. If `$IMU` shows `int=1` for ever and `ok=0`, the line needs a pull-up or is not connected. |
| Current sign | Not confirmed which way is charging: `batt_sign`, step 5. |
| State of charge | A voltage curve from memory, steadied by `batt_mohm` if you set it. An estimate, good to ten percent or so. |
| 1PPS timing | Assumes the NMEA sentence describes the second that began at the pulse just before it (true of most receivers; not confirmed for the ATGM336H). Step 4 checks it against internet time. |
| Motion task | The speed profile now runs in a task of its own, so that a slow link cannot leave a motor unsupervised. New code, never run. Step 7 with the motors free of the mechanics first. |
| Encoder fall-back | With an encoder missing the axis runs on its step count instead of stopping. Step 8. |
| Size | 1.79 MB of a 1.97 MB slot (90 %). There is little room for more. |
| Azimuth speed | `az_vmax` starts at 10 degrees a second, the only speed tried at 124.44 steps a degree. |

Also not known: whether Bluetooth, WiFi, the GPS, the IMU and both motors together are within
what the board's 3.3 V regulator can supply.

## Libraries

| Part | Read with | Second I2C bus? |
|---|---|---|
| MT6701 encoders | a few lines in the sketch | Yes: the sketch names the bus in each call (`Wire` for azimuth, `Wire1` for elevation). |
| INA226 | a few lines in the sketch, from TI's data sheet (SBOS547) | Yes: it is written for `Wire1`. |
| GPS | an NMEA reader in the sketch (GGA and RMC, any talker ID) | not I2C |
| WS2812B LED | `rgbLedWrite()` of the ESP32 core (RMT) | not I2C |
| BNO080 / BNO085 | SparkFun BNO08x library 1.0.6, kept in `src/bno08x` | It is on bus 0, and its `begin()` is handed `Wire`. It keeps one bus for the whole library, so it could be given `Wire1` instead, but not two IMUs on two buses. |

Nothing has to be installed besides the ESP32 core 3.x. One line of the SparkFun library was
changed: its "I2C address found" print to the USB port is taken out, because the USB port
carries GS-232 and must never get text nobody asked for.

## 0. Before power

- [ ] The ESP32 dev board is a WROOM-32 (not S2, S3 or C3: they have no Bluetooth Classic).
- [ ] Motors unplugged for steps 1 to 6.
- [ ] Never USB power and the board's own 5 V at the same time unless the board is built for it.

## 1. Load the firmware

- [ ] Hertzmes > SETUP > ROTATOR > FIRMWARE LOADER. **WHICH BOARD: V2 CARRIER BOARD.** Pick the
      USB port, LOAD FIRMWARE, hold BOOT if asked.
- [ ] Terminal: `$VER` answers `OpenRotator 2.0.0`.
- [ ] The LED lights. With no sensors answering it flashes red quickly; that is correct.
- [ ] Leave it five minutes and ask `$VER` again: it still answers. (The first V1 board went
      silent with all its radios on.)

## 2. What answers on the buses

- [ ] `$SCAN`. Expect:
      `I2C bus0 (...): 06 4A` or `06 4B` (azimuth encoder, IMU) and `I2C bus1 (...): 06 40`
      (elevation encoder, battery monitor), then a line for each sensor, then `OK`.
- [ ] An address missing here is wiring or a strap, not firmware. Note that `06` is in the
      range some scanners skip; this one does not.

## 3. Encoders, one at a time

- [ ] `$ENC` a few times with the axis still: `AZ raw=` is steady to a tenth of a degree.
- [ ] Turn azimuth slowly by hand one whole turn, asking `$ENC` as you go: `raw` runs smoothly
      through 0 to 360 once, with no jumps and no stretch where it crawls or races.
      (If it jumps about or repeats four times a turn, the register layout is wrong: tell me.)
- [ ] Same for elevation.
- [ ] Hertzmes: ROTATOR TOOLS > SET UP > SENSORS shows ANSWERING for both and counts the turn.
- [ ] Which way is up: if `raw` falls when the antenna turns clockwise (seen from above) or
      rises, set `az_edir` / `el_edir` to -1 (SETTINGS tab, or the FLIP ENCODER buttons).

## 4. GPS

- [ ] `$GPS` indoors: `ok=1`, `bytes` and `sentences` rising, `bad=0`, `fix=0`.
      `ok=0` with `bytes` rising and `sentences=0` means the baud rate is wrong (`$SET gps_baud 38400`
      and so on); `bytes=0` means nothing is arriving on GPIO 16.
- [ ] Outdoors or at a window, after a few minutes: `fix=1`, a believable `lat` / `lon` / `alt`,
      `sats` of 5 or more, `utc=` the right time, `pps=1`, and `pulses` going up by one a second.
- [ ] `pps=0` with a fix and `pulses` standing still: the 1PPS wire (GPIO 4).
- [ ] Hertzmes: ROTATOR TOOLS > STATUS shows the position and "on the pulse". With the computer on
      internet time (SETUP > TIME > INTERNET TIME), the STATUS line "this computer's clock is ... s
      off it" should read within about 0.05 s over Bluetooth or WiFi. If it reads close to a whole
      second out, the pulse-and-sentence assumption is wrong: tell me.

## 5. Battery monitor

- [ ] `$BATT`: `ok=1 id=5449/2260` (or `2261`), `v=` within 0.05 V of a multimeter on the pack.
- [ ] With nothing running `a=` is small. Plug the charger in: if `a` goes NEGATIVE,
      `$SET batt_sign -1`. Charging must read positive, and `chg=1`.
- [ ] `shunt_uV` divided by 10,000 is amps for a 0.01 ohm shunt; compare with a meter if you can.
- [ ] The limits: `$SET batt_warn 20` (above the pack's voltage). After three seconds `$BATT` shows
      `low=1` and the LED flashes amber slowly. `$SET batt_warn 13.6` and it clears.
- [ ] `$SET batt_cut 20`: after three seconds `cut=1`, `$STAT` says `STATE=NOPOWER`, the LED flashes
      red, and a jog is refused. `$SET batt_cut 12.8` and it clears. (Motors can stay unplugged.)

## 6. IMU

- [ ] `$IMU`: `ok=1 addr=4A` (or `4B`), `acc` rising from 0 towards 3 as the board is moved about
      in a figure of eight (the IMU calibrating its compass).
- [ ] If `$SCAN` shows neither 4A nor 4B on bus 0: the GY-BNO08X chooses its interface with its PS0
      and PS1 pins, and both must be LOW for I2C. The connection list leaves them unconnected, which
      only works if the breakout pulls them down itself. Tie both to GND and try again. (ADO only
      chooses between 4A and 4B; the firmware looks for both.)
- [ ] Turn the board flat on the table: `hdg` changes smoothly through 360. Turn it CLOCKWISE seen
      from above: `hdg` must RISE. If it falls, `$SET hdg_dir 1`.
- [ ] Point the edge of the base that the rotator's 0 degree mark faces at a known magnetic bearing
      (a hand compass, away from the motors). Set `hdg_off` so that `hdg` reads that bearing.
- [ ] Tilt the board 20 degrees: `roll` / `pitch` follow and `hdg` hardly moves.
- [ ] With the motors mounted and holding (step 7): does `hdg` shift when the drivers switch on?
      Stepper motors and the encoder magnets are magnets. If it shifts more than a few degrees the
      IMU has to sit further from them.
- [ ] While this runs, `$TLM` now and then: `"enc":{"az":"ok"` stays ok (the IMU shares its bus).

## 7. Motors (free of the mechanics first)

- [ ] Motors plugged in, nothing attached to the shafts. `$STAT`: `STATE=IDLE`.
- [ ] Hertzmes: ROTATOR TOOLS > SET UP. Hold AZ RIGHT: the azimuth motor turns smoothly and stops
      when you let go. Same for the other three buttons.
- [ ] Stop Hertzmes talking in mid jog (close the port): the motor stops by itself within about five
      seconds (`timeout_s`).
- [ ] On the mechanics: SET NORTH and SET LEVEL, then MEASURE each axis and APPLY SCALE if it offers.
      Measure azimuth over a whole turn (`devtools\rotor_survey.py`) rather than trusting four seconds.
- [ ] Send it somewhere from the ROTOR page. It gets there, `STATE=IDLE`, no fault.
- [ ] Hold an axis by hand during a move: `STALL_AZ` / `STALL_EL` within half a second, the LED
      flashes red, CLEAR FAULT clears it.
- [ ] A long move while asking `$TLM` once a second over USB: the motion stays smooth.

## 8. A sensor going away

- [ ] Unplug the elevation encoder with the board running: within a second or two `$TLM` shows
      `"el":"missing"` and `"faults":["enc_el"]`, the LED flashes red, and AZIMUTH STILL MOVES.
      Elevation jogs too; a go-to is refused until SET LEVEL has been pressed.
- [ ] Plug it back in: the fault clears by itself within a second.
- [ ] Same with the GPS, the IMU and the battery monitor, one at a time: the fault appears, the
      rest carries on, and it clears by itself when the part is back.

## 9. Links and telemetry

- [ ] Bluetooth: pair `Rotator-XXXX`, connect in Hertzmes on the outgoing COM port. The ROTOR page
      shows a second line with battery, heading and GPS. The LED turns blue.
- [ ] WiFi: join the controller's own network (password 12345678) or have it join yours
      (ROTATOR TOOLS > NETWORK). Connect by WiFi: the same second line, now from port 4534.
- [ ] A plain rotctld program (`rotctl -m 2 -r 192.168.4.1:4533 p`) still gets a position and
      nothing else.
- [ ] A plain GS-232 terminal on USB sees nothing unless it asks.
- [ ] Port 4534 by hand (`ncat 192.168.4.1 4534`): a JSON line a second; type
      `{"set":{"led_bright":10}}` and the LED dims, with `{"t":"ack","ok":1}` back.
- [ ] ROTATOR TOOLS > FIRMWARE > UPDATE OVER THIS LINK, over Bluetooth: it finishes (about five
      minutes), the controller comes back as 2.0.0 and the settings are still there.

## 10. The LED

- [ ] Idle, nothing connected, everything answering: steady green.
- [ ] A program connected: steady blue.
- [ ] Low battery (step 5): amber, slow flash. Fault (step 8): red, fast flash.
- [ ] `$LED FF00FF` shows magenta at full brightness; `$LED AUTO` gives it back.
- [ ] `$SET led_bright 5` is dim, 255 is full.

## What to send back

For anything that fails: the `$SCAN` output, and the `$TLM` line. Those two say nearly everything.
