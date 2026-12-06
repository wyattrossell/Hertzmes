"""Tests must not depend on what happens to be plugged into this computer."""

import pytest

from hertzmes import alertsound, winsound
from hertzmes.rig import cm108


@pytest.fixture(autouse=True)
def no_real_keying_interface(monkeypatch):
    """A Digirig Lite left connected must never be seen, opened or keyed by a test: tests that
    are about that interface put their own stand-in in its place."""
    monkeypatch.setattr(cm108, "backend", cm108._Nowhere())


@pytest.fixture(autouse=True)
def no_real_sound_settings(monkeypatch):
    """No test may read, let alone change, which sound device Windows uses by default."""
    monkeypatch.setattr(winsound, "backend", winsound._Nowhere())


@pytest.fixture(autouse=True)
def no_real_alert_sounds(monkeypatch):
    """No test makes a noise on this computer's speaker: what would have been played is kept."""
    played = []
    monkeypatch.setattr(alertsound, "player", lambda samples, rate, speaker: played.append((len(samples), rate, speaker)))
    monkeypatch.setattr(alertsound, "stopper", lambda: None)
    return played
