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
    from . import backup, cluster, config
    from .ui import knob, splash

    splash.set_app_icon(app)

    restored = backup.apply_pending()         # a restore chosen in SETUP > BACKUP, put in place before anything is opened
    # this start's picture (one of twenty-four, in turn), up while the slow part of the start goes on
    shown, next_picture = splash.show(config.load_json(config.data_dir() / "settings.json", {}))
    ctx = Ctx()
    ctx.settings.set("splash_next", next_picture)
    win = MainWindow(ctx)
    knob.install(ctx, win)                    # the tuning knob and foot switch (does nothing while switched off)
    app.aboutToQuit.connect(ctx.shutdown)     # always unkey and release ports on exit
    win.resize(1024, 640)
    if ctx.settings.get("fullscreen"):
        win.showFullScreen()
    else:
        win.show()
    if shown is not None:
        shown.finish_when_ready(win)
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
    from .ui import update_ui
    update_ui.install(ctx, win)               # asks: install the newer version now, or be reminded later
    ctx.check_updates()                       # a newer version on GitHub? (every start, quiet when offline)
    rotor_cfg = ctx.settings.get("rotor")
    if restored is not None:
        (ctx.info if restored.ok else ctx.error)(restored.text)
    if rotor_cfg.get("type", "none") != "none" and not moved:
        ctx.rotor.connect_rotor(rotor_cfg)
    return app.exec()
