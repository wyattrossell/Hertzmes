"""The spoken fox hunt: how numbers are worded, when a level is worth saying, and the queue that
never falls behind. Windows' voice itself is not used here: a stand-in makes the sound."""

import threading
import time

import numpy as np
import pytest

from hertzmes import speak


class Voice:
    """A stand-in for Windows' voice: every sentence is `seconds` of sound."""

    def __init__(self, seconds=0.3, fail=None):
        self.seconds, self.fail, self.asked = seconds, fail, []

    def render(self, text):
        self.asked.append(text)
        if self.fail:
            raise self.fail
        return np.full(int(self.seconds * 8000), 0.1, dtype=np.float32), 8000


def wait(cond, seconds=4.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_numbers_are_worded_as_a_person_says_them():
    assert speak.bearing_words(47) == "zero four seven degrees"
    assert speak.bearing_words(359.6) == "zero zero zero degrees" and speak.bearing_words(360) == "zero zero zero degrees"
    assert speak.bearing_words(205.4) == "two zero five degrees"
    assert speak.level_words(-42.3) == "minus 42" and speak.level_words(30.2) == "30" and speak.level_words(-0.2) == "0"
    assert speak.distance_words(30) == "100 feet" and speak.distance_words(100) == "350 feet"
    assert speak.distance_words(3) == "10 feet"
    assert speak.distance_words(1931) == "1.2 miles" and speak.distance_words(1609.344) == "1 mile"
    assert speak.distance_words(4828) == "3 miles" and speak.distance_words(40_000) == "25 miles"
    assert speak.callsign_words("w4xyz-9") == "W 4 X Y Z dash 9" and speak.callsign_words("Bob") == "Bob"
    assert speak.callsign_words("KN4VFF/P") == "K N 4 V F F stroke P"


def test_a_level_is_said_only_when_it_has_moved_and_not_too_often():
    talk = speak.LevelTalk(step_db=4.0, gap_s=3.0)
    assert talk.due(-60.0, 0.0)                          # the first reading
    assert not talk.due(-60.5, 10.0) and not talk.due(-57.0, 20.0)       # nothing worth saying: silence
    assert talk.due(-50.0, 21.0)                         # it has moved, and time has passed
    talk.reset()
    assert talk.due(-60.0, 0.0) and not talk.due(-50.0, 1.0)             # moved, but too soon after the last
    assert talk.due(-50.0, 3.5) and talk.said == -50.0
    assert not talk.due(-49.0, 30.0) and talk.due(-55.0, 30.0)


def test_the_queue_never_falls_behind(monkeypatch):
    voice = Voice(0.4)
    monkeypatch.setattr(speak, "backend", voice)
    played, lock = [], threading.Lock()
    s = speak.Speaker(lambda samples, rate: played.append((len(samples), rate, time.monotonic())), gap_s=0.05)
    s.say("one")
    assert wait(lambda: len(played) == 1)                # at once
    for text in ("two", "three", "  four   and  five "):     # all while "one" is being heard
        s.say(text)
    assert wait(lambda: len(played) == 2) and wait(s.idle)
    assert voice.asked == ["one", "four and five"]       # only the newest of those waiting is said
    assert played[1][2] - played[0][2] >= 0.4            # and not on top of the one before
    assert played[0][:2] == (3200, 8000)
    s.say("six")
    assert wait(lambda: len(played) == 3)
    s.say("seven")
    s.hush()                                             # what waits is forgotten
    assert wait(s.idle) and voice.asked[-1] == "six"
    s.say("")
    s.close()
    s.say("after closing")
    time.sleep(0.1)
    assert voice.asked[-1] == "six"


def test_no_voice_is_said_once_and_plainly(monkeypatch):
    monkeypatch.setattr(speak, "backend", Voice(fail=speak.SpeakError("Windows has no voice to speak with.")))
    told, played = [], []
    s = speak.Speaker(lambda *a: played.append(a), told.append)
    s.say("one")
    assert wait(lambda: told == ["Windows has no voice to speak with."])
    s.say("two")
    assert wait(lambda: len(speak.backend.asked) == 2) and wait(s.idle)
    assert len(told) == 1 and not played
    # a speaker that will not take the sound is said too, in words
    monkeypatch.setattr(speak, "backend", Voice(0.05))
    told2 = []
    s2 = speak.Speaker(lambda *a: 1 / 0, told2.append)
    s2.say("one")
    assert wait(lambda: len(told2) == 1) and "Nothing could be said aloud" in told2[0]
    s.close(), s2.close()


def test_silence_round_a_sentence_is_cut_off():
    x = np.zeros(8000, dtype=np.float32)
    x[3000:5000] = 0.5
    assert abs(len(speak.trim(x, 8000)) - 2800) <= 1     # a twentieth of a second kept either side
    assert len(speak.trim(np.zeros(100, dtype=np.float32), 8000)) == 0
    with pytest.raises(speak.SpeakError):
        speak._Nowhere().render("anything")
