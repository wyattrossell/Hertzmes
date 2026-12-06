"""The operator's own alert sounds: reading a WAV file, keeping a copy, playing it."""

import wave

import numpy as np
import pytest

from hertzmes import alertsound


def wav(path, seconds=0.5, rate=8000, width=2, channels=1, level=0.25):
    t = np.arange(int(seconds * rate)) / rate
    x = level * np.sin(2 * np.pi * 440 * t)
    if width == 1:
        raw = ((x * 127) + 128).astype(np.uint8).tobytes()
    elif width == 2:
        raw = (x * 32767).astype("<i2").tobytes()
    elif width == 3:
        v = (x * 8388607).astype(np.int32)
        raw = b"".join(int(s).to_bytes(3, "little", signed=True) for s in v)
    else:
        raw = (x * 2147483647).astype("<i4").tobytes()
    if channels == 2:
        frames = np.frombuffer(raw, np.uint8).reshape(-1, width)
        raw = np.repeat(frames, 2, axis=0).tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(raw)
    return path


@pytest.mark.parametrize("width,channels", [(1, 1), (2, 1), (2, 2), (3, 1), (4, 2)])
def test_every_ordinary_kind_of_wav_is_read_and_brought_to_one_level(tmp_path, width, channels):
    x, rate = alertsound.load(wav(tmp_path / "a.wav", width=width, channels=channels))
    assert rate == 8000 and x.dtype == np.float32 and len(x) == 4000
    assert abs(float(np.max(np.abs(x))) - alertsound.LEVEL) < 0.02          # a quiet file is not a quiet alert
    spectrum = np.abs(np.fft.rfft(x))
    assert abs(int(np.argmax(spectrum)) * rate / len(x) - 440) < 5          # and it is still the same sound


def test_a_long_sound_is_cut_and_a_wrong_file_is_refused_in_plain_words(tmp_path):
    x, rate = alertsound.load(wav(tmp_path / "long.wav", seconds=20))
    assert len(x) == int(alertsound.MAX_S * rate)
    (tmp_path / "song.mp3").write_bytes(b"ID3" + bytes(2000))
    with pytest.raises(ValueError, match="not a WAV"):
        alertsound.load(tmp_path / "song.mp3")
    with pytest.raises(ValueError, match="could not be read"):
        alertsound.load(tmp_path / "missing.wav")
    with pytest.raises(ValueError, match="silent"):
        alertsound.load(wav(tmp_path / "quiet.wav", level=0.0))


def test_a_copy_is_kept_so_the_original_may_go(tmp_path):
    src = wav(tmp_path / "ding.wav")
    kept = alertsound.adopt(src, "dxcc", tmp_path / "sounds")
    assert kept == tmp_path / "sounds" / "dxcc.wav" and kept.read_bytes() == src.read_bytes()
    src.unlink()
    assert alertsound.load(kept)[1] == 8000
    assert alertsound.adopt(kept, "dxcc", tmp_path / "sounds") == kept       # choosing the copy itself is harmless
    with pytest.raises(ValueError):
        alertsound.adopt(kept, "no such alert", tmp_path / "sounds")
    (tmp_path / "bad.wav").write_text("not a sound")
    with pytest.raises(ValueError):
        alertsound.adopt(tmp_path / "bad.wav", "grid", tmp_path / "sounds")
    assert not (tmp_path / "sounds" / "grid.wav").exists()


def test_playing_goes_to_the_speaker_named_and_failure_is_only_reported(tmp_path, no_real_alert_sounds):
    assert alertsound.play(wav(tmp_path / "a.wav"), "Speakers (Realtek(R) Audio)")
    assert no_real_alert_sounds == [(4000, 8000, "Speakers (Realtek(R) Audio)")]
    assert not alertsound.play(tmp_path / "gone.wav", "")                    # the caller beeps instead
    assert len(no_real_alert_sounds) == 1


def test_the_name_shown_is_the_one_the_operator_chose():
    assert alertsound.name_of({"grid": {"name": "ding.wav", "file": "x"}}, "grid") == "ding.wav"
    assert alertsound.name_of({}, "grid") == "" and alertsound.name_of(None, "grid") == ""
