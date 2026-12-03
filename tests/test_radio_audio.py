"""A radio's sound device is opened 'raw', so Windows does not run its sound processing on it.

Found on the user's Digirig on 2026-12-01: on an ordinary shared stream Windows' noise
suppression faded a receiver's open-squelch hiss from -19 dBFS to below -100 dBFS in three
seconds, and would do the same to any signal that is not speech. The computer's own microphone
and speaker are left alone.
"""
import pytest

from hertzmes import audio
from hertzmes.rig import models
from hertzmes.rig.other import ManualRig
from hertzmes.rig.presets import Preset, build_rig
from hertzmes.voice import VoiceLink

RAW = 7                                             # stands for PortAudio's eStreamOptionRaw


class Settings:
    def __init__(self, auto_convert=False):
        self.auto_convert = auto_convert
        self._streaminfo = type("Info", (), {"streamOption": 0})()


class Stream:
    def __init__(self, kind, device, extra):
        self.kind, self.device = kind, device
        self.raw = extra is not None and extra._streaminfo.streamOption == RAW

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


class WinSd:
    """Windows as the program sees it: 0 laptop microphone, 1 laptop speaker, 2 radio in, 3 radio out."""
    DEVICES = [("Laptop mic", 1, 0), ("Laptop speaker", 0, 2), ("Radio RX", 1, 0), ("Radio TX", 0, 2)]
    WasapiSettings = Settings
    _lib = type("Lib", (), {"eStreamOptionRaw": RAW})

    def __init__(self, api="Windows WASAPI", refuse_raw=False):
        self.api, self.refuse_raw = api, refuse_raw
        self.streams, self.refused = [], 0
        self.default = type("D", (), {"hostapi": 0})()

    def query_hostapis(self, index=None):
        api = {"name": self.api, "default_input_device": 0, "default_output_device": 1}
        return api if index is not None else [api]

    def query_devices(self, index=None):
        devs = [{"name": n, "hostapi": 0, "max_input_channels": i, "max_output_channels": o}
                for n, i, o in self.DEVICES]
        return devs if index is None else devs[index]

    def _open(self, kind, device, extra_settings=None, **kw):
        s = Stream(kind, device, extra_settings)
        if s.raw and self.refuse_raw:
            self.refused += 1
            raise RuntimeError("this device has no raw mode")
        self.streams.append(s)
        return s

    def InputStream(self, device, **kw):
        return self._open("in", device, **kw)

    def OutputStream(self, device, **kw):
        return self._open("out", device, **kw)


def test_raw_is_asked_for_only_when_wanted():
    sd = WinSd()
    assert audio._extra(sd, 2)._streaminfo.streamOption == 0
    extra = audio._extra(sd, 2, raw=True)
    assert extra._streaminfo.streamOption == RAW and extra.auto_convert is True
    assert audio._extra(WinSd(api="MME"), 2, raw=True) is None            # only WASAPI has it


def test_an_older_sound_library_without_the_option_still_opens():
    sd = WinSd()
    sd._lib = object()                              # no eStreamOptionRaw to be had
    assert audio._extra(sd, 2, raw=True)._streaminfo.streamOption == 0


def test_radio_stream_is_raw_and_falls_back_when_the_device_refuses():
    sd = WinSd()
    assert audio.radio_stream(sd, sd.InputStream, 2, samplerate=48000).raw
    assert audio.radio_stream(sd, sd.OutputStream, 3, samplerate=48000).raw
    stubborn = WinSd(refuse_raw=True)
    s = audio.radio_stream(stubborn, stubborn.InputStream, 2, samplerate=48000)
    assert not s.raw and stubborn.refused == 1 and stubborn.streams == [s]


def test_speech_opens_the_radio_raw_and_the_computers_own_devices_as_before():
    sd = WinSd()
    link = VoiceLink(sd=sd)
    assert link.start("Radio RX", "Radio TX")
    try:
        how = {(s.kind, s.device): s.raw for s in sd.streams}
        assert how == {("in", 2): True, ("out", 1): False,          # radio -> speaker
                       ("in", 0): False, ("out", 3): True}          # microphone -> radio
    finally:
        link.stop()


def test_tm_v71_without_cat_is_a_hand_tuned_two_band_radio():
    model = models.get("kenwood-tmv71a-nocat")
    assert model.protocol == "manual" and model.bands == ("2m", "70cm") and not model.cat_ptt
    assert isinstance(build_rig(Preset("V71", model.id, ptt="rts", ptt_port="COM99")), ManualRig)
    with pytest.raises(Exception):
        build_rig(Preset("V71", model.id, ptt="rts"))               # a keying line needs a port


# ---- a radio keyed by its own VOX --------------------------------------------------------------------------
def test_a_vox_lead_is_a_tone_as_loud_as_the_message_in_front_of_it():
    import numpy as np

    from hertzmes import dsp

    msg = (0.4 * np.sin(2 * np.pi * 1700 * np.arange(6000) / dsp.FS)).astype(np.float32)
    out = dsp.vox_lead(msg, 500)
    lead = out[:len(out) - len(msg)]
    assert len(lead) == dsp.FS // 2 and np.array_equal(out[len(lead):], msg)     # the message itself untouched
    assert abs(float(np.max(np.abs(lead))) - 0.4) < 0.01 and out.dtype == np.float32
    spectrum = np.abs(np.fft.rfft(lead))
    assert abs(np.fft.rfftfreq(len(lead), 1 / dsp.FS)[int(np.argmax(spectrum))] - 1000) < 5
    assert abs(lead[0]) < 0.01 and abs(lead[-1]) < 0.01                             # no click at either end
    assert len(dsp.vox_lead(msg, 0)) == len(msg) and len(dsp.vox_lead(msg, 100, rate=48_000)) == len(msg) + 4800
    assert len(dsp.vox_lead(np.zeros(0, dtype=np.float32), 500)) == 0
