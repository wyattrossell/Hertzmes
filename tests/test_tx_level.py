"""The transmit sound level belongs to the radio (2026-12-20: a TM-V71A wanted 35 % at a Windows level
where an FT-891 wanted 10 and a handheld 50; one setting for all of them could not be right)."""
import os

import pytest

pytest.importorskip("PySide6")


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzmes.ui.context import Ctx
    c = Ctx()
    yield c
    c.shutdown()
    app.processEvents()


class _Rig:
    def __init__(self, preset, real):
        self.preset, self.connected, self._real = preset, True, real

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_a_preset_keeps_its_own_level_and_old_files_load(tmp_path):
    from hertzmes.rig.presets import Preset, PresetStore
    store = PresetStore(tmp_path / "presets.json")
    store.presets = [Preset(name="A", model_id="sim"), Preset(name="B", model_id="sim")]
    store.save()
    assert store.set_tx_level("A", 35) and not store.set_tx_level("nobody", 10)
    again = PresetStore(tmp_path / "presets.json")
    assert again.get("A").tx_level == 35 and again.get("B").tx_level == 0


def test_the_level_follows_the_connected_radio(ctx, monkeypatch):
    from hertzmes.rig.presets import Preset
    a, b = Preset(name="A", model_id="sim"), Preset(name="B", model_id="sim")
    ctx.presets.presets = [a, b]
    ctx.set("tx_level", 50)
    real = ctx.rig
    monkeypatch.setattr(ctx, "rig", _Rig(a, real))
    assert ctx.tx_level() == 50                      # none of its own yet: the general setting
    ctx.set_tx_level(35)
    assert ctx.tx_level() == 35 and ctx.settings.get("tx_level") == 50
    monkeypatch.setattr(ctx, "rig", _Rig(b, real))
    assert ctx.tx_level() == 50                      # the other radio is not touched
    ctx.set_tx_level(10)
    monkeypatch.setattr(ctx, "rig", _Rig(a, real))
    assert ctx.tx_level() == 35
    ctx.rig.connected = False
    ctx.set_tx_level(60)                             # nothing connected: the general setting
    assert ctx.settings.get("tx_level") == 60 and a.tx_level == 35 and b.tx_level == 10
