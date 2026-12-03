"""Tests must not depend on what happens to be plugged into this computer."""

import pytest

from hertzmes.rig import cm108


@pytest.fixture(autouse=True)
def no_real_keying_interface(monkeypatch):
    """A Digirig Lite left connected must never be seen, opened or keyed by a test: tests that
    are about that interface put their own stand-in in its place."""
    monkeypatch.setattr(cm108, "backend", cm108._Nowhere())
