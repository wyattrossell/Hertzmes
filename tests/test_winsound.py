"""Windows' default speaker and microphone, kept off the radio: the rule, against a stand-in system.

What the real system does was seen on 2026-12-02: plugging a Digirig in made it Windows' default
speaker and microphone at once, three times that day."""

import pytest

from hertzmes import winsound
from hertzmes.winsound import IN, OUT, Endpoint

COMPUTER = "00000000-0000-0000-ffff-ffffffffffff"
SPK = Endpoint("{0.0.0.00000000}.{spk}", "Speakers (Realtek(R) Audio)", OUT, COMPUTER)
MIC = Endpoint("{0.0.1.00000000}.{mic}", "Microphone Array (Realtek(R) Audio)", IN, COMPUTER)
STEAM = Endpoint("{0.0.0.00000000}.{steam}", "Speakers (Steam Streaming Speakers)", OUT, COMPUTER)
OCULUS = Endpoint("{0.0.1.00000000}.{oculus}", "Headset Microphone (Oculus Virtual Audio Device)", IN, COMPUTER)
RIG_OUT = Endpoint("{0.0.0.00000000}.{rigout}", "Speakers (USB Audio Device)", OUT, "box-digirig")
RIG_IN = Endpoint("{0.0.1.00000000}.{rigin}", "Microphone (USB Audio Device)", IN, "box-digirig")
ALL = [STEAM, SPK, OCULUS, MIC, RIG_OUT, RIG_IN]


class System:
    def __init__(self, eps, out=None, mic=None):
        self.eps = list(eps)
        self.defaults = {OUT: out.id if out else "", IN: mic.id if mic else ""}
        self.changes, self.refuse = [], False

    def endpoints(self):
        return list(self.eps)

    def default(self, flow):
        return self.defaults[flow].upper()            # Windows is not careful about the case of ids

    def set_default(self, ident):
        if self.refuse:
            raise OSError("access denied")
        ep = next(e for e in self.eps if e.id == ident)
        self.defaults[ep.flow] = ident
        self.changes.append(ep.name)


class Settings(dict):
    def put(self, key, value):
        self[key] = value


@pytest.fixture
def system(monkeypatch):
    def make(eps=ALL, out=SPK, mic=MIC):
        s = System(eps, out, mic)
        monkeypatch.setattr(winsound, "backend", s)
        return s
    return make


def guard(settings, names=("Speakers (USB Audio Device)", "Microphone (USB Audio Device)"), boxes=()):
    settings.setdefault("sound_guard", True)
    return winsound.Guard(settings.get, settings.put, lambda: list(names), lambda: list(boxes))


# ---- which devices are a radio's ------------------------------------------------------------------------
def test_a_radios_devices_are_the_ones_presets_name_and_both_halves_of_their_interface():
    only_out = winsound.radio_ids(ALL, ["Speakers (USB Audio Device)"])
    assert only_out == {RIG_OUT.id, RIG_IN.id}        # the microphone half of the same interface too
    assert winsound.radio_ids(ALL, [], ["box-digirig"]) == {RIG_OUT.id, RIG_IN.id}    # known by its keying chip
    assert winsound.radio_ids(ALL, ["", "sdr"]) == set()
    # a preset that names the laptop's own speaker does not make every built-in device a radio's
    assert winsound.radio_ids(ALL, [SPK.name]) == {SPK.id}


def test_real_devices_come_before_pretend_ones():
    radio = {RIG_OUT.id, RIG_IN.id}
    assert [e.name for e in winsound.candidates(OUT, ALL, radio)] == [SPK.name, STEAM.name]
    assert [e.name for e in winsound.candidates(IN, ALL, radio)] == [MIC.name, OCULUS.name]


def test_the_default_is_found_whatever_the_case_of_its_id(system):
    system()
    assert winsound.default(OUT) == SPK and winsound.default(IN) == MIC
    system(out=None, mic=None)
    assert winsound.default(OUT) is None


# ---- the rule -------------------------------------------------------------------------------------------
def test_a_sane_default_is_remembered_once_and_nothing_is_changed(system):
    s = system()
    st = Settings()
    assert guard(st).look() == []
    assert st["own_speaker"] == SPK.name and st["own_microphone"] == MIC.name and not s.changes
    s.defaults[OUT] = STEAM.id                        # Windows moves to another device that is no radio's
    assert guard(st).look() == [] and st["own_speaker"] == SPK.name       # what was remembered stays


def test_a_pretend_default_is_not_what_is_remembered_when_there_is_a_real_device(system):
    s = system(mic=OCULUS)                            # as found on the user's laptop with the Digirig unplugged
    st = Settings()
    guard(st).look()
    assert st["own_microphone"] == MIC.name and not s.changes
    s2 = system(eps=[STEAM, OCULUS], out=STEAM, mic=OCULUS)                # nothing real: then that is what there is
    st2 = Settings()
    guard(st2).look()
    assert st2["own_speaker"] == STEAM.name and st2["own_microphone"] == OCULUS.name and not s2.changes


def test_the_radios_interface_as_default_is_put_back(system):
    s = system()
    st = Settings()
    g = guard(st)
    g.look()                                          # the computer's own devices are known
    s.defaults.update({OUT: RIG_OUT.id, IN: RIG_IN.id})       # the interface is plugged in: Windows takes it
    found = g.look()
    assert [(f.kind, f.flow, f.was.name, f.now.name) for f in found] == [
        ("fixed", OUT, RIG_OUT.name, SPK.name), ("fixed", IN, RIG_IN.name, MIC.name)]
    assert s.changes == [SPK.name, MIC.name] and winsound.default(OUT) == SPK
    assert g.look() == [] and len(s.changes) == 2     # and then it is left alone


def test_with_nothing_remembered_the_operator_is_asked(system):
    s = system(out=RIG_OUT, mic=RIG_IN)               # the first time the program runs, already wrong
    st = Settings()
    found = guard(st).look()
    assert [(f.kind, f.flow) for f in found] == [("choose", OUT), ("choose", IN)]
    assert [e.name for e in found[0].choices] == [SPK.name, STEAM.name] and not s.changes
    assert "own_speaker" not in st


def test_the_remembered_device_gone_means_asking_again(system):
    s = system(eps=[STEAM, RIG_OUT, RIG_IN, OCULUS], out=RIG_OUT, mic=RIG_IN)
    st = Settings(own_speaker=SPK.name, own_microphone=MIC.name)           # headphones that are not plugged in now
    found = guard(st).look()
    assert [f.kind for f in found] == ["choose", "choose"] and not s.changes


def test_only_the_radio_and_nothing_else_is_left_alone_quietly(system):
    s = system(eps=[RIG_OUT, RIG_IN], out=RIG_OUT, mic=RIG_IN)
    assert guard(Settings()).look() == [] and not s.changes


def test_switched_off_it_only_reports(system):
    s = system(out=RIG_OUT)
    st = Settings(sound_guard=False, own_speaker=SPK.name)
    found = guard(st).look()
    assert [(f.kind, f.flow) for f in found] == [("warn", OUT)] and not s.changes


def test_windows_refusing_is_reported_not_raised(system):
    s = system(out=RIG_OUT)
    s.refuse = True
    found = guard(Settings(own_speaker=SPK.name)).look()
    assert [(f.kind, f.why) for f in found] == [("failed", "access denied")]


def test_an_interface_known_only_by_its_keying_chip_counts_before_any_preset_names_it(system):
    s = system(out=RIG_OUT)
    st = Settings(own_speaker=SPK.name)
    assert [f.kind for f in guard(st, names=(), boxes=("box-digirig",)).look()] == ["fixed"]
    assert s.changes == [SPK.name]


# ---- the operator's choice --------------------------------------------------------------------------------
def test_choosing_remembers_the_device_and_makes_it_the_default(system):
    s = system(out=RIG_OUT, mic=RIG_IN)
    st = Settings()
    g = guard(st)
    assert g.choose(OUT, SPK.name) == SPK
    assert st["own_speaker"] == SPK.name and s.changes == [SPK.name] and winsound.default(OUT) == SPK
    with pytest.raises(OSError, match="radio's sound device"):
        g.choose(IN, RIG_IN.name)
    with pytest.raises(OSError, match="not connected"):
        g.choose(IN, "Headset (gone)")
    s.refuse = True
    with pytest.raises(OSError, match="access denied"):
        g.choose(IN, MIC.name)
    assert "own_microphone" not in st


def test_with_nothing_put_in_its_place_nothing_can_be_read_or_changed():
    assert winsound.endpoints() == [] and winsound.default(OUT) is None     # conftest: never the real system
    with pytest.raises(OSError):
        winsound.set_default(SPK)
    assert guard(Settings()).look() == []
