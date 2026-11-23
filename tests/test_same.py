"""Weather radio alert bursts (SAME): made by the module's own encoder, spoiled in the ways a
receiver spoils them, and read back. Nothing here has heard a real transmitter."""

import time

import numpy as np
import pytest

from hertzmes import same
from hertzmes.dsp import FS

HEADER = "ZCZC-WXR-TOR-021025-021119-021193+0045-1231432-KJKL/NWS-"
GAP = np.zeros(FS, dtype=np.float32)


def _decode(audio, block=None, flush=False):
    d = same.Decoder()
    out = []
    for i in range(0, len(audio), block or len(audio)):
        out += d.feed(audio[i:i + (block or len(audio))])
    return out + (d.flush() if flush else [])


def _noisy(audio, sigma, seed=1):
    return audio + sigma * np.random.default_rng(seed).standard_normal(len(audio))


def _tilt(audio, db):
    """Raise the mark tone by `db` over the space tone, the way pre-emphasis (or, with a minus,
    de-emphasis) slopes the audio band: here a steady slope from 1 to 3 kHz, level outside."""
    f = np.clip(np.fft.rfftfreq(len(audio), 1 / FS), 1000.0, 3000.0)
    slope = db / (20 * np.log10(same.MARK / same.SPACE))
    return np.fft.irfft(np.fft.rfft(audio) * (f / 1800.0) ** slope, len(audio))


def _stretch(audio, ratio):
    """The same sound from a sound card whose clock runs `ratio` times fast."""
    n = int(len(audio) * ratio)
    return np.interp(np.arange(n) / ratio, np.arange(len(audio)), audio)


def _shift(audio, hz):
    """Every frequency moved up by `hz`, as a mistuned sideband receiver would."""
    spec = np.fft.fft(audio)
    n = len(audio)
    spec[n // 2 + 1:] = 0
    spec[1:n // 2] *= 2
    return (np.fft.ifft(spec) * np.exp(2j * np.pi * hz * np.arange(n) / FS)).real


def _bursts(texts, level=0.5):
    """One burst for each text, a second apart; None is a burst lost in noise."""
    parts = []
    for i, text in enumerate(texts):
        if text is None:
            n = len(same.burst(next(t for t in texts if t is not None)))
            parts.append(0.3 * np.random.default_rng(40 + i).standard_normal(n).astype(np.float32))
        else:
            parts.append(same.burst(text, level))
        parts.append(GAP)
    return np.concatenate(parts)


def _only(alerts, raw=HEADER):
    assert [a.raw for a in alerts] == [raw]
    return alerts[0]


# ---- the round trip ----------------------------------------------------------------------
def test_clean_round_trip_and_what_the_alert_says():
    audio = same.encode(HEADER)
    assert audio.dtype == np.float32 and abs(np.abs(audio).max() - 0.5) < 0.01
    a = _only(_decode(audio))
    assert a.kind == "alert"
    assert (a.originator, a.originator_name) == ("WXR", "National Weather Service")
    assert (a.event, a.event_name) == ("TOR", "Tornado Warning")
    assert [x.code for x in a.areas] == ["021025", "021119", "021193"]
    assert [(x.part, x.state, x.county, x.state_name) for x in a.areas][1] == (0, "21", "119", "Kentucky")
    assert (a.duration_min, a.day, a.hour, a.minute, a.station) == (45, 123, 14, 32, "KJKL/NWS")
    assert a.summary() == ("Tornado Warning from the National Weather Service (station KJKL/NWS), "
                           "for 3 areas in Kentucky, for 45 minutes from 14:32 UTC on day 123.")


def test_reported_once_and_only_when_the_third_burst_is_in():
    audio = same.encode(HEADER)
    third = 2 * len(audio) // 3
    d = same.Decoder()
    assert d.feed(audio[:third]) == []
    _only(d.feed(audio[third:]))
    assert d.feed(np.zeros(5 * FS)) == [] and d.flush() == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_noisy(seed):
    audio = same.encode(HEADER)                         # 0.5 peak is 0.125 of power: this is 10 dB
    _only(_decode(_noisy(audio, np.sqrt(0.0125), seed)))


@pytest.mark.parametrize("db", [-6.0, 6.0, -10.0, 10.0])
def test_one_tone_weaker_than_the_other(db):
    t = np.arange(FS) / FS
    mark, space = (np.std(_tilt(np.sin(2 * np.pi * f * t), db)) for f in (same.MARK, same.SPACE))
    assert abs(20 * np.log10(mark / space) - db) < 0.1
    audio = _tilt(same.encode(HEADER), db)
    _only(_decode(audio))               # the gaps are then not quite silent: 1e-17 or so
    _only(_decode(_noisy(audio, 0.02)))


@pytest.mark.parametrize("level", [0.02, 0.9])
def test_quiet_and_loud(level):
    _only(_decode(same.encode(HEADER, level)))
    _only(_decode(_noisy(same.encode(HEADER, level), level / 5)))


@pytest.mark.parametrize("ratio", [0.995, 1.005])
def test_sound_card_clock_half_a_percent_off(ratio):
    _only(_decode(_noisy(_stretch(same.encode(HEADER), ratio), 0.05)))


@pytest.mark.parametrize("hz", [-30.0, 30.0])
def test_tones_a_little_off_frequency(hz):
    _only(_decode(_shift(same.encode(HEADER), hz)))


def test_any_block_size_gives_what_one_block_gives():
    audio = np.concatenate([same.encode(HEADER), np.zeros(FS // 2), same.encode_eom(), np.zeros(4 * FS)])
    audio = _noisy(audio, 0.08).astype(np.float32)
    whole = _decode(audio)
    assert [a.raw for a in whole] == [HEADER, "NNNN"]
    for block in (1, 7, 160, 599, 600, 4096, 12345):
        assert _decode(audio, block) == whole, block


def test_the_longest_header():
    areas = "".join(f"-0{21000 + 2 * i + 1:05d}" for i in range(31))
    header = f"ZCZC-CIV-CEM{areas}+0130-3652359-WXYZ/FM -"
    assert len(header) == same.MAX_TEXT == 252
    a = _only(_decode(_noisy(same.encode(header), 0.05)), header)
    assert len(a.areas) == 31 and a.duration_min == 90 and a.station == "WXYZ/FM"


# ---- three bursts into one ---------------------------------------------------------------
@pytest.mark.parametrize("lost", [0, 1, 2])
def test_one_burst_destroyed(lost):
    texts = [HEADER] * 3
    texts[lost] = None
    audio = _noisy(_bursts(texts), 0.03)
    _only(_decode(audio, flush=True))                           # a recording that ends there
    _only(_decode(np.concatenate([audio, np.zeros(3 * FS)])))    # or the receiver simply goes on


def test_a_burst_cut_short_does_not_spoil_the_other_two():
    audio = _bursts([HEADER] * 3)
    start = len(same.burst(HEADER)) + FS
    audio[start + 6000:start + len(same.burst(HEADER))] = 0
    _only(_decode(audio))


def test_only_one_burst_heard():
    _only(_decode(_noisy(_bursts([None, HEADER, None]), 0.03), flush=True))
    wrong = HEADER.replace("TOR", "T\x8fR")
    assert _decode(_noisy(_bursts([None, wrong, None]), 0.03), flush=True) == []


@pytest.mark.parametrize("which", [0, 1, 2])
@pytest.mark.parametrize("wrong", [HEADER.replace("021119", "021179"),      # still looks like a header
                                   HEADER.replace("TOR", "T\x8fR"),
                                   HEADER.replace("ZCZC", "ZCZK"),
                                   HEADER[:-1] + "="])
def test_a_wrong_character_in_one_burst_is_outvoted(which, wrong):
    texts = [HEADER] * 3
    texts[which] = wrong.encode("latin-1")
    _only(_decode(_bursts(texts)))


def test_a_different_wrong_character_in_each_burst_is_outvoted():
    texts = [HEADER.replace("WXR", "WXS"), HEADER.replace("0045", "0145"), HEADER.replace("KJKL", "KJKM")]
    assert all(same.parse(t) is not None for t in texts)
    _only(_decode(_bursts(texts)))


def test_the_vote_is_bit_by_bit():
    assert same._vote([b"ZCZC-A", b"ZCZC-B", b"ZCZC-C"]) == b"ZCZC-C"       # 41, 42, 43 hex: two of three
    assert same._vote([b"ABCDE", b"ABC", b"ABCDE"]) == b"ABCDE"
    assert same._vote([b"ABCDE", b"ABC", b"ABCDX"]) is None


# ---- the end of the message --------------------------------------------------------------
def test_end_of_message():
    a = _only(_decode(_noisy(same.encode_eom(), 0.05)), "NNNN")
    assert a.kind == "end" and a.areas == [] and a.summary() == "End of the alert message."
    _only(_decode(_bursts([b"NNNN", None, b"NNNN"]), flush=True), "NNNN")
    _only(_decode(_bursts([b"NNNN", b"NNNM", b"NNNN"])), "NNNN")


def test_alert_voice_and_end_in_one_stream():
    voice = 0.2 * np.sin(2 * np.pi * 1050 * np.arange(8 * FS) / FS)     # the 1050 Hz warning tone
    audio = np.concatenate([same.encode(HEADER), voice, same.encode_eom()])
    got = _decode(_noisy(audio, 0.03), block=1024)
    assert [a.kind for a in got] == ["alert", "end"] and got[0].raw == HEADER


# ---- nothing out of nothing --------------------------------------------------------------
def _speechlike(seconds, seed=5):
    """A buzz with moving formants and syllables: nothing like speech to listen to, but busy
    in the same part of the band, and passing through both tones."""
    rng = np.random.default_rng(seed)
    t = np.arange(seconds * FS) / FS
    pitch = 120 + 25 * np.sin(2 * np.pi * 0.7 * t) + 10 * np.sin(2 * np.pi * 3.1 * t)
    phase = 2 * np.pi * np.cumsum(pitch) / FS
    out = np.zeros(len(t))
    for h in range(1, 28):
        f = h * pitch
        formants = sum(np.exp(-((f - c) / 180.0) ** 2) for c in
                       (600 + 300 * np.sin(2 * np.pi * 1.3 * t), 1800 + 500 * np.sin(2 * np.pi * 0.9 * t),
                        2600 + 200 * np.sin(2 * np.pi * 2.3 * t)))
        out += formants * np.sin(h * phase + rng.uniform(0, 6.28))
    out *= 0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 3.7 * t + 1.0))        # syllables
    return 0.5 * out / np.abs(out).max() + 0.01 * rng.standard_normal(len(t))


def test_noise_speech_and_tones_alone_give_nothing():
    rng = np.random.default_rng(9)
    t = np.arange(20 * FS) / FS
    warble = np.where(np.sin(2 * np.pi * 37 * t) > 0, np.sin(2 * np.pi * same.MARK * t),
                      np.sin(2 * np.pi * same.SPACE * t))
    for audio in (0.3 * rng.standard_normal(60 * FS), 0.001 * rng.standard_normal(20 * FS),
                  np.zeros(10 * FS), _speechlike(30), 0.5 * np.sin(2 * np.pi * same.MARK * t),
                  0.5 * np.sin(2 * np.pi * 1050 * t), 0.5 * warble):
        assert _decode(audio, flush=True) == []


def test_a_preamble_with_nothing_after_it_gives_nothing():
    assert _decode(_bursts([b"", b"ZC", b"QQQQ-WXR-TOR-"]), flush=True) == []


# ---- the tables --------------------------------------------------------------------------
def test_tables():
    for code, name in (("TOR", "Tornado Warning"), ("SVR", "Severe Thunderstorm Warning"),
                       ("FFW", "Flash Flood Warning"), ("RWT", "Required Weekly Test"),
                       ("RMT", "Required Monthly Test"), ("TOA", "Tornado Watch"),
                       ("CAE", "Child Abduction Emergency"), ("EAN", "Emergency Action Notification")):
        assert same.EVENTS[code] == name and same.event_name(code) == name
    assert same.event_name("XYW") == "Unknown warning (XYW)"
    assert same.event_name("XYA") == "Unknown watch (XYA)" and same.event_name("XYZ") == "Unknown event (XYZ)"
    assert all(len(k) == 3 and k.isupper() for k in same.EVENTS)
    assert set(same.ORIGINATORS) == {"EAS", "CIV", "WXR", "PEP"}
    assert (same.STATES["21"], same.STATES["48"], same.STATES["72"]) == ("Kentucky", "Texas", "Puerto Rico")
    assert len([k for k in same.STATES if int(k) <= 56]) == 51              # fifty states and the District
    assert not {"03", "07", "14", "43", "52"} & set(same.STATES)            # numbers FIPS never gave out
    assert all(len(k) == 2 and k.isdigit() for k in same.STATES)


def test_parse_takes_only_a_header_that_is_all_there():
    assert same.parse(HEADER).event == "TOR" and same.parse(HEADER.encode()).raw == HEADER
    assert same.parse("NNNN").kind == "end"
    changes = (("+0045", "+0075"), ("-123", "-000"), ("-123", "-367"), ("1432", "2432"), ("1432", "1460"),
               ("021119", "02111"), ("WXR", "wxr"), ("ZCZC", "ZCZK"), ("KJKL/NWS", "KJKL-NWS"))
    for bad in [HEADER.replace(a, b) for a, b in changes] + [
            HEADER[:-1], HEADER + "-", "ZCZC-WXR-TOR+0045-1231432-KJKL/NWS-", "", "NNN"]:
        assert bad != HEADER and same.parse(bad) is None, bad


def test_summary_wording():
    def said(header):
        return same.parse(header).summary()

    assert said("ZCZC-EAS-RWT-539001+0100-0010000-WABC/FM -") == (
        "Required Weekly Test from a broadcast station or cable system (station WABC/FM), "
        "for 1 area in Ohio, for 1 hour from 00:00 UTC on day 1.")
    assert "for all of Kentucky, for 1 hour 30 minutes" in said("ZCZC-CIV-CEM-021000+0130-1231432-KJKL/NWS-")
    assert "for 3 areas in Kentucky, Ohio and Indiana, for 2 hours" in said(
        "ZCZC-WXR-SVR-021025-039001-018003+0200-1231432-KJKL/NWS-")
    assert "for 2 areas in Kentucky and state number 99," in said(
        "ZCZC-WXR-SVR-021025-099001+0015-1231432-KJKL/NWS-")
    assert said("ZCZC-PEP-EAN-000000+0015-1231432-WHITEHSE-").startswith(
        "Emergency Action Notification from the national Primary Entry Point system (station WHITEHSE), "
        "for the whole United States, for 15 minutes")
    assert said("ZCZC-ABC-XYW-021025+0015-1231432-KJKL/NWS-").startswith(
        "Unknown warning (XYW) from originator ABC (station")
    area = same.parse("ZCZC-WXR-SVR-721025+0015-1231432-KJKL/NWS-").areas[0]
    assert (area.part, area.part_name, area.state, area.county) == (7, "southwest", "21", "025")


# ---- speed -------------------------------------------------------------------------------
def test_twenty_seconds_take_far_less_than_five():
    rng = np.random.default_rng(3)
    audio = np.concatenate([same.encode(HEADER), same.encode_eom()])
    audio = np.concatenate([audio, np.zeros(20 * FS - len(audio))]) + 0.1 * rng.standard_normal(20 * FS)
    audio = audio.astype(np.float32)
    t0 = time.perf_counter()
    got = _decode(audio, block=1200)
    took = time.perf_counter() - t0
    assert [a.kind for a in got] == ["alert", "end"]
    assert took < 2.0, took
