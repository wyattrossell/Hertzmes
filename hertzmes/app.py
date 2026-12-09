"""Application entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .ui.context import Ctx
from .ui.main_window import MainWindow


def main(argv=None) -> int:
    app = QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("Hertzmes")
    app.setStyle("Fusion")
    from . import backup, cluster
    from .ui import knob

    restored = backup.apply_pending()         # a restore chosen in SETUP > BACKUP, put in place before anything is opened
    ctx = Ctx()
    win = MainWindow(ctx)
    knob.install(ctx, win)                    # the tuning knob and foot switch (does nothing while switched off)
    app.aboutToQuit.connect(ctx.shutdown)     # always unkey and release ports on exit
    win.resize(1024, 640)
    if ctx.settings.get("fullscreen"):
        win.showFullScreen()
    else:
        win.show()
    moved = restored is not None and restored.other_computer     # another computer's ports: connect nothing by itself
    last = ctx.presets.get(ctx.settings.get("last_preset") or "")
    if last and not moved:
        ctx.rig.connect_preset(last)
    ctx.time.apply_startup()                  # restore the chosen time source
    ctx.apply_wsjtx()                         # listen for WSJT-X's reports if that is switched on
    ctx.apply_gateway()                       # the mail gateway, if it is switched on (SETUP > GATEWAY)
    ctx.apply_direct()                        # answering direct-mail calls, if that is switched on (MSG page)
    ctx.apply_sound_guard()                   # Windows' default speaker and microphone kept off the radio
    ctx.apply_aprsis()                        # the APRS internet feed, only if it was switched on (MAP > MY APRS)
    cluster.apply(ctx)                        # the DX cluster, only if it was left switched on (MORE > SPOTS)
    if ctx.lotw_in_use():                    # an operator who uses LoTW gets its user list kept fresh (weekly)
        ctx.fetch_lotw_users(only_if_stale=True)
    rotor_cfg = ctx.settings.get("rotor")
    if restored is not None:
        (ctx.info if restored.ok else ctx.error)(restored.text)
    if rotor_cfg.get("type", "none") != "none" and not moved:
        ctx.rotor.connect_rotor(rotor_cfg)
    return app.exec()
