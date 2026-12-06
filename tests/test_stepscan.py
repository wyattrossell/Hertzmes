"""A transceiver stepped across a band: the picture put together from the sound of each step."""

import numpy as np

from hertzmes import scan

SPAN, BINS = 3000.0, 1024


def sound(dial, stations, gain=0.0):
    """The spectrum of an upper-sideband radio's sound on `dial`: noise, and a peak for each station in its filter."""
    rng = np.random.default_rng(int(dial) % 9973)
    db = -60.0 + gain + rng.normal(0, 1.0, BINS)
    for rf, snr in stations:
        pitch = rf - dial
        if 0 < pitch < SPAN:
            db[int(pitch / (SPAN / BINS))] += snr
    return db


def run(stepper, stations, passes=1, gains=None):
    now, tuned, guard = 0.0, stepper.dial, 0
    while stepper.passes < passes:
        guard += 1
        assert guard < 100_000
        now += 0.085
        gain = (gains or {}).get(tuned, 0.0)
        nxt = stepper.feed(sound(tuned, stations, gain), now, tuned)
        if nxt is not None:
            tuned = nxt
    return now


def test_stations_end_up_on_their_own_frequencies_whatever_step_they_were_heard_on():
    stations = [(14_010_250.0, 30.0), (14_047_900.0, 25.0), (14_099_500.0, 35.0)]
    st = scan.Stepper(14_000_000, 14_100_000, SPAN, BINS)
    assert st.dials[0] == 14_000_000 - 300 and len(st.dials) == 42 and st.dials[1] - st.dials[0] == 2400
    took = run(st, stations)
    db, f_lo, bin_hz = st.spectrum()
    assert f_lo == 14_000_000 and bin_hz == 50.0 and len(db) >= 2000
    found = scan.detect(db, f_lo, bin_hz)
    assert [round(s.freq / 100) * 100 for s in found] == [14_010_200, 14_047_900, 14_099_500] or \
        all(min(abs(s.freq - rf) for s in found) < 120 for rf, _ in stations), [s.freq for s in found]
    assert len(found) == 3
    assert 15 < took < 40 and abs(st.pass_s - took) < 12             # about twenty seconds for 100 kHz


def test_a_step_that_was_louder_does_not_look_like_a_signal():
    st = scan.Stepper(7_100_000, 7_130_000, SPAN, BINS)
    gains = {st.dials[3]: 18.0, st.dials[7]: -12.0}                  # the radio's automatic gain at work
    run(st, [(7_112_000.0, 28.0)], gains=gains)
    db, f_lo, bin_hz = st.spectrum()
    found = scan.detect(db, f_lo, bin_hz)
    assert len(found) == 1 and abs(found[0].freq - 7_112_000) < 120, [(s.freq, s.snr) for s in found]


def test_nothing_is_taken_until_the_radio_is_on_the_step_and_has_settled():
    st = scan.Stepper(14_000_000, 14_010_000, SPAN, BINS, settle_s=0.3, rows=2)
    row = sound(st.dial, [])
    assert st.feed(row, 0.0, 14_250_000) is None                     # the radio is still somewhere else
    assert st.feed(row, 0.1, st.dial) is None                        # arrived: the settling begins
    assert st.feed(row, 0.2, st.dial) is None and st.feed(row, 0.39, st.dial) is None
    assert st.feed(row, 0.41, st.dial) is None                       # first row taken
    assert st.feed(row, 0.5, st.dial) == st.dials[1]                 # second: on to the next step
    assert st.feed(row, 0.6, st.dials[0]) is None                    # the radio has not moved yet: wait
    db, _, _ = st.spectrum()
    assert np.all(db[60:] == 0.0)                                    # steps not visited are flat


def test_an_fm_radio_is_stepped_by_its_meter_channel_by_channel():
    st = scan.MeterStepper(146_400_000, 146_600_000, 5000)
    assert len(st.dials) == 41 and st.dials[24] == 146_520_000
    now, tuned = 0.0, st.dial
    while not st.passes:
        now += 0.25
        level = 54.0 if tuned == 146_520_000 else 6.0                # S9 on one channel, S1 on the rest
        nxt = st.feed(level, now, tuned)
        tuned = nxt if nxt is not None else tuned
    db, f_lo, bin_hz = st.spectrum()
    assert bin_hz == 5000 and int(np.argmax(db)) == 24 and db[24] == 48.0 and db[0] == 0.0
    assert abs((f_lo + 24.5 * bin_hz) - 146_520_000) < 1
    assert st.feed(None, now + 1, st.dial) is None                   # a radio with no reading: nothing is made up


def test_the_stretch_to_step_across():
    bands = [("20m", 14_000_000, 14_350_000), ("2m", 144_000_000, 148_000_000)]
    assert scan.step_range(14_074_000, "band", bands) == (14_000_000.0, 14_350_000.0)
    assert scan.step_range(14_074_000, 100_000, bands) == (14_024_000.0, 14_124_000.0)
    assert scan.step_range(10_000_000, "band", bands) == (9_750_000.0, 10_250_000.0)
    assert scan.step_range(150_000, 500_000, bands)[0] == 100_000.0
