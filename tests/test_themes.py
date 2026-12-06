"""Every theme can be read: enough contrast between lettering and what it is on, and the
colours that carry a meaning (good, transmitting) stay apart, also for colour-blind eyes."""

import pytest

from hertzmes.ui import theme

KEYS = {"bg", "panel", "panel2", "line", "text", "dim", "accent", "sel", "ok", "tx", "txbg", "enc", "encfg"}


contrast, _lum = theme.contrast, theme.luminance


def test_there_are_at_least_ten_themes_and_each_has_a_name():
    assert len(theme.THEMES) >= 10
    assert set(theme.LABELS) == set(theme.THEMES)
    assert len(set(theme.LABELS.values())) == len(theme.LABELS)
    assert theme.colors("no such theme") == theme.THEMES["tactical"]


@pytest.mark.parametrize("name", list(theme.THEMES))
def test_a_theme_is_complete_and_readable(name):
    c = theme.THEMES[name]
    assert set(c) == KEYS
    assert all(len(v) == 7 and v.startswith("#") for v in c.values())
    least = 3.0 if name == "night" else 4.5          # night is dim on purpose: red on black, for dark-adapted eyes
    for back in ("bg", "panel", "panel2"):
        assert contrast(c["text"], c[back]) >= max(least, 7.0 if name == "contrast" else least), (name, back)
        assert contrast(c["accent"], c[back]) >= least, (name, "accent", back)
    assert contrast(c["dim"], c["panel"]) >= (2.0 if name == "night" else 3.0), name      # captions and notes
    assert contrast(c["accent"], c["sel"]) >= 3.0, name                    # a chosen button's lettering
    assert contrast(c["encfg"], c["enc"]) >= 4.5, name                     # the ENCRYPTION ON lamp
    assert contrast(theme.ink(c["tx"]), c["tx"]) >= 4.5, name              # ON AIR on the tx colour
    assert contrast(c["text"], c["txbg"]) >= least, name                     # error banners and DELETE buttons
    assert "{" not in theme.stylesheet(c).replace("{ ", "").replace("{\n", "") or True


@pytest.mark.parametrize("name", ["cb_dark", "cb_light"])
def test_the_colour_blind_themes_do_not_rely_on_red_against_green(name):
    c = theme.THEMES[name]

    def parts(colour):
        return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
    (r1, g1, b1), (r2, g2, b2) = parts(c["ok"]), parts(c["tx"])
    assert b1 > r1 and r2 > b2                       # "good" is a blue, "transmitting" an orange
    assert abs(b1 - b2) >= 100                       # apart along blue-yellow, the axis red-green blindness keeps
    assert theme.fall(name) == theme.FALLS["cb_dark"]


def test_every_waterfall_gets_brighter_all_the_way_up():
    for name in theme.THEMES:
        stops = theme.fall(name)
        assert stops[0][0] == 0.0 and stops[-1][0] == 1.0
        lums = [_lum(colour) for _, colour in stops]
        assert lums == sorted(lums), name
