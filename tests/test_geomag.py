"""Magnetic declination (true north from a compass heading): the World Magnetic Model sum in
hertzmes/geomag.py, held to NOAA's own published test values for WMM2025
(tests/data/WMM2025_TEST_VALUES.txt, fetched from ncei.noaa.gov on 2026-12-06)."""
from pathlib import Path

from hertzmes import geomag

VALUES = Path(__file__).parent / "data" / "WMM2025_TEST_VALUES.txt"


def rows():
    out = []
    for line in VALUES.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        out.append(line.split())
    return out


def test_the_model_file_is_noaa_s_wmm2025():
    m = geomag.model()
    assert (m.epoch, m.name, m.n_max, m.until) == (2025.0, "WMM-2025", 12, 2030.0)
    assert m.g[1][0] == -29351.8 and m.h[1][1] == 4545.4 and m.gd[1][0] == 12.0 and m.hd[12][12] == -0.1


def test_every_one_of_noaa_s_test_values_is_met():
    table = rows()
    assert len(table) == 12
    for v in table:
        year, alt, lat, lon = (float(x) for x in v[:4])
        f = geomag.field(lat, lon, alt, year)
        want_x, want_y, want_z, want_h, want_f, want_inc, want_dec = (float(x) for x in v[4:11])
        assert abs(f.x - want_x) < 0.1 and abs(f.y - want_y) < 0.1 and abs(f.z - want_z) < 0.1, v
        assert abs(f.h - want_h) < 0.1 and abs(f.f - want_f) < 0.1, v
        assert abs(f.inclination - want_inc) < 0.01, v
        assert abs((f.declination - want_dec + 180.0) % 360.0 - 180.0) < 0.01, v
        assert f.valid


def test_true_heading_and_the_end_of_the_model():
    # London, Kentucky: a compass points about six degrees west of true north there in these years
    dec, valid = geomag.declination(37.13, -84.08, 0.38, when=1796515200.0)        # 2026-12-06
    assert -7.0 < dec < -5.0 and valid
    assert abs(geomag.true_heading(100.0, 37.13, -84.08, 0.38, when=1796515200.0) - (100.0 + dec)) < 1e-9
    assert geomag.true_heading(2.0, 37.13, -84.08, when=1796515200.0) > 350.0       # it wraps
    assert abs(geomag.decimal_year(1796515200.0) - 2026.93) < 0.01
    late = geomag.field(37.13, -84.08, 0.0, 2031.5)
    assert not late.valid and -12.0 < late.declination < 0.0      # still an answer, and it says it is out of date
    assert not geomag.field(37.13, -84.08, 0.0, 2024.5).valid
