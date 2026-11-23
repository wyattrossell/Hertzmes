"""Direction finding with a rotator: the survey's steps and its answer, against a pretend
rotator and a pretend directional antenna."""

import math

from hertzmes import df


def _run(source_az, beam=60.0, start_az=200.0, speed=30.0, floor=-90.0, peak=-50.0, stuck_at=None):
    """Turn a pretend antenna (a lobe `beam` degrees wide) round a signal arriving from
    `source_az`. The pretend rotator moves `speed` degrees a second."""
    s = df.Survey()
    now, az = 0.0, start_az
    target = s.start(now, az)
    asked = [target]
    while s.state not in ("done", "failed") and now < 600:
        now += 0.2
        if target is not None and (stuck_at is None or az < stuck_at):      # a jammed rotator goes no further
            d = (target - az + 180) % 360 - 180
            az = (az + max(-speed * 0.2, min(speed * 0.2, d))) % 360
        off = abs((az - source_az + 180) % 360 - 180)
        level = max(floor, peak - 12.0 * (off / (beam / 2)) ** 2)        # 12 dB down at the lobe's edge
        nxt = s.update(now, az, level)
        if nxt is not None:
            target = nxt
            asked.append(nxt)
    return s, asked, now


def test_finds_the_direction_between_the_measured_points():
    for source in (0.0, 47.0, 123.0, 181.0, 268.0, 352.0):
        s, asked, took = _run(source)
        assert s.state == "done" and len(s.readings) == 24
        bearing, contrast = s.result()
        assert abs((bearing - source + 180) % 360 - 180) < 4.0, (source, bearing)
        assert contrast > 30
        assert "Strongest toward" in df.describe(bearing, contrast) and "clear peak" in df.describe(bearing, contrast)


def test_one_sweep_starting_where_the_antenna_is():
    s, asked, took = _run(90.0, start_az=200.0)
    assert asked[0] == 195 and asked == [(195 + 15 * k) % 360 for k in range(24)]      # round once, no doubling back
    assert took < 24 * (15 / 30 + 1.0 + 1.5) + 10                                      # turn + settle + measure, each step
    assert s.progress == 1.0 and s.target is None


def test_a_signal_from_everywhere_gives_no_direction():
    s, _, _ = _run(100.0, beam=100000.0)                 # an antenna with no lobe to speak of
    bearing, contrast = s.result()
    assert contrast < 1.0 and df.describe(bearing, contrast).startswith("No clear direction")


def test_a_rotator_that_stops_is_reported():
    s, _, _ = _run(90.0, start_az=10.0, stuck_at=100.0)
    assert s.state == "failed" and "did not reach 120°" in s.problem and "it is at 102°" in s.problem
    assert 0 < s.progress < 1 and s.result() is not None  # what was measured before it stuck is kept


def test_words_for_a_result():
    assert "(north)" in df.describe(358.0, 15.0) and "(south-west)" in df.describe(225.0, 15.0)
    assert "rough guide" in df.describe(90.0, 5.0)
    assert df.Survey().result() is None
    assert math.isclose(df._apart(350, 10), 20.0) and df._apart(10, 350) == 20.0
