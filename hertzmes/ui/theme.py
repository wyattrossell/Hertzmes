"""Colour themes and the application stylesheet.

Touch targets are at least 44 logical px tall; scrollbars and list rows are
sized for fingers and gloves rather than a mouse.
"""

from __future__ import annotations

THEMES: dict[str, dict[str, str]] = {
    # dark olive / amber - default
    "tactical": dict(bg="#0a0e0b", panel="#121913", panel2="#1a241c", line="#2e3d31",
                     text="#d5dfd0", dim="#7f8f7e", accent="#ffb000", sel="#26351f",
                     ok="#5fd35f", tx="#ff3b30", txbg="#4a0f0c",
                     enc="#c77dff", encfg="#000000"),
    # red on black - preserves night vision
    "night": dict(bg="#000000", panel="#0d0000", panel2="#170000", line="#4a0b08",
                  text="#e0352b", dim="#8a211b", accent="#ff5a4d", sel="#2a0503",
                  ok="#e0352b", tx="#ff8a80", txbg="#5a0c08",
                  enc="#ff5a4d", encfg="#000000"),
    # high contrast for direct sunlight
    "day": dict(bg="#eef0e8", panel="#ffffff", panel2="#e1e5d8", line="#8b947f",
                text="#10140f", dim="#566052", accent="#0b5c1e", sel="#cfe3c4",
                ok="#0b7a24", tx="#c4140a", txbg="#f6c9c5",
                enc="#6a1b9a", encfg="#ffffff"),
    # a light theme without the glare: cream paper, brown ink
    "paper": dict(bg="#ece5d5", panel="#f6f1e4", panel2="#e0d7c3", line="#a89c82",
                  text="#2b2620", dim="#655c4d", accent="#8a4b0f", sel="#e3d2a8",
                  ok="#2f6b2f", tx="#b3261e", txbg="#f0cfc8",
                  enc="#6a1b9a", encfg="#ffffff"),
    # a cool light theme: pale blue-grey
    "arctic": dict(bg="#e6edf3", panel="#f5f8fb", panel2="#d5e0ea", line="#8fa3b5",
                   text="#14212c", dim="#4d6176", accent="#0b5cab", sel="#c5dcf2",
                   ok="#0f6f5c", tx="#c4140a", txbg="#f6c9c5",
                   enc="#6a1b9a", encfg="#ffffff"),
    # deep navy, sky-blue lettering
    "navy": dict(bg="#07101d", panel="#0d1a2e", panel2="#14253f", line="#2a4265",
                 text="#d3e2f4", dim="#7c93b0", accent="#4fc3ff", sel="#12335a",
                 ok="#5fd38a", tx="#ff4d4d", txbg="#4a1014",
                 enc="#c77dff", encfg="#000000"),
    # neutral dark grey
    "slate": dict(bg="#15171a", panel="#1d2024", panel2="#272b31", line="#3d434c",
                  text="#e4e7eb", dim="#8d959f", accent="#6cb6ff", sel="#243447",
                  ok="#57d38c", tx="#ff5c5c", txbg="#4a1414",
                  enc="#c77dff", encfg="#000000"),
    # hot pink and teal over a purple dusk: the look of a neon coast city at sunset
    "sunset": dict(bg="#140a24", panel="#1d0f33", panel2="#2a1547", line="#5a2d82",
                   text="#f6e3ff", dim="#a788c7", accent="#ff5fae", sel="#3a1a5e",
                   ok="#2ee6d6", tx="#ff8a3c", txbg="#5a2410",
                   enc="#ffd84f", encfg="#000000"),
    # a green-screen terminal
    "retro": dict(bg="#020a02", panel="#061206", panel2="#0b1d0b", line="#1f4d1f",
                  text="#33e05c", dim="#22963f", accent="#b6ff3c", sel="#0f2e12",
                  ok="#33e05c", tx="#ff5a36", txbg="#4a1408",
                  enc="#c77dff", encfg="#000000"),
    # a valve radio: dark bakelite, cream lettering, the orange glow of the dial
    "vintage": dict(bg="#1c120b", panel="#261910", panel2="#342216", line="#5c3f28",
                    text="#f1dfc0", dim="#a88d6a", accent="#ff9a2e", sel="#4a2c14",
                    ok="#9bd35f", tx="#ff4a36", txbg="#55140c",
                    enc="#c77dff", encfg="#000000"),
    # white and yellow on black, for weak eyes
    "contrast": dict(bg="#000000", panel="#000000", panel2="#1c1c1c", line="#9a9a9a",
                     text="#ffffff", dim="#c8c8c8", accent="#ffff00", sel="#2e2e00",
                     ok="#00ff66", tx="#ff5050", txbg="#660000",
                     enc="#ff66ff", encfg="#000000"),
    # colours that stay apart for the common kinds of colour blindness (the Okabe-Ito set):
    # "good" is blue and "transmitting" is vermilion, never green against red
    "cb_dark": dict(bg="#0e1116", panel="#161b22", panel2="#1f2630", line="#3b4656",
                    text="#e6e9ee", dim="#8b96a5", accent="#f0e442", sel="#2b3340",
                    ok="#56b4e9", tx="#e8702a", txbg="#4a2100",
                    enc="#cc79a7", encfg="#000000"),
    "cb_light": dict(bg="#f2f2ee", panel="#ffffff", panel2="#e2e2dc", line="#8a8a84",
                     text="#111111", dim="#55554f", accent="#005a8e", sel="#cfe4f2",
                     ok="#0072b2", tx="#b34700", txbg="#f7d9c4",
                     enc="#8c3a6e", encfg="#ffffff"),
}

# what each is called in SETUP > STATION, in the order offered
LABELS: dict[str, str] = {
    "tactical": "TACTICAL", "night": "NIGHT (RED)", "day": "DAY (SUNLIGHT)", "paper": "PAPER (SOFT DAY)",
    "arctic": "ARCTIC (COOL DAY)", "navy": "BLUE", "slate": "SLATE", "sunset": "NEON SUNSET",
    "retro": "RETRO (GREEN SCREEN)", "vintage": "VINTAGE RADIO", "contrast": "HIGH CONTRAST",
    "cb_dark": "COLOR-BLIND SAFE (DARK)", "cb_light": "COLOR-BLIND SAFE (DAY)",
}

# the waterfall's colours, weakest to strongest. A theme not listed uses the tactical ones
# (a waterfall is dark whatever the theme: it is the signals that have to stand out).
FALLS: dict[str, list] = {
    "tactical": [(0.0, "#020403"), (0.3, "#0b3d22"), (0.6, "#3fae4a"), (0.82, "#ffb000"), (1.0, "#ffffff")],
    "night": [(0.0, "#000000"), (0.5, "#6a0b07"), (0.85, "#ff3b30"), (1.0, "#ffc7c0")],
    "navy": [(0.0, "#00040a"), (0.3, "#062a5c"), (0.6, "#1f8fd6"), (0.85, "#9be7ff"), (1.0, "#ffffff")],
    "slate": [(0.0, "#000000"), (0.3, "#10305a"), (0.6, "#2f9e8f"), (0.85, "#f2d74e"), (1.0, "#ffffff")],
    "sunset": [(0.0, "#070212"), (0.3, "#3b0f70"), (0.55, "#c2267a"), (0.8, "#ff8a3c"), (1.0, "#fff3b0")],
    "retro": [(0.0, "#000000"), (0.5, "#0b5a1e"), (0.85, "#33e05c"), (1.0, "#eaffea")],
    "vintage": [(0.0, "#050201"), (0.4, "#5a2a08"), (0.75, "#ff9a2e"), (1.0, "#fff1d0")],
    "contrast": [(0.0, "#000000"), (0.6, "#808080"), (0.9, "#ffff00"), (1.0, "#ffffff")],
    # dark blue to yellow, even steps of brightness: readable without telling red from green
    "cb_dark": [(0.0, "#00204d"), (0.2, "#31446b"), (0.4, "#666970"), (0.6, "#958f78"), (0.8, "#cbba69"),
                (1.0, "#ffea46")],
}
FALLS["cb_light"] = FALLS["cb_dark"]


def fall(name: str) -> list:
    return FALLS.get(name, FALLS["tactical"])


def label_of(name: str) -> str:
    return LABELS.get(name, name.upper())


MONO = '"Consolas", "Cascadia Mono", "Courier New", monospace'
SANS = '"Bahnschrift", "Segoe UI", "Arial", sans-serif'


def colors(name: str) -> dict[str, str]:
    return THEMES.get(name, THEMES["tactical"])


def luminance(colour: str) -> float:
    """How bright "#rrggbb" is, 0 to 1, the way contrast is reckoned (WCAG)."""
    def lin(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def ink(on: str) -> str:
    """Black or white, whichever is easier to read on that colour."""
    return "#000000" if contrast("#000000", on) >= contrast("#ffffff", on) else "#ffffff"


def stylesheet(c: dict[str, str]) -> str:
    return f"""
* {{ font-family: {SANS}; font-size: 14px; color: {c['text']}; }}
QWidget {{ background: {c['bg']}; }}
QLabel {{ background: transparent; }}
QLabel[kind="caption"] {{ color: {c['dim']}; font-size: 11px; }}
QLabel[kind="value"] {{ font-family: {MONO}; font-size: 20px; color: {c['accent']}; }}
QLabel[kind="status"] {{ font-family: {MONO}; font-size: 13px; color: {c['dim']}; }}
QLabel[kind="title"] {{ font-size: 16px; font-weight: 700; color: {c['accent']}; }}
QLabel[kind="note"] {{ color: {c['dim']}; font-size: 12px; }}

QPushButton {{
    background: {c['panel2']}; border: 1px solid {c['line']}; border-radius: 3px;
    min-height: 44px; padding: 0 8px; font-weight: 600;
}}
QPushButton:pressed {{ background: {c['accent']}; color: {c['bg']}; }}
QPushButton:checked {{ background: {c['sel']}; border: 1px solid {c['accent']}; color: {c['accent']}; }}
QPushButton:disabled {{ color: {c['dim']}; background: {c['panel']}; }}
QPushButton[kind="nav"] {{
    background: {c['panel']}; border: none; border-left: 4px solid {c['panel']};
    border-radius: 0; min-height: 36px; font-size: 13px; padding: 0 4px;
}}
QPushButton[kind="nav"]:checked {{
    background: {c['sel']}; border-left: 4px solid {c['accent']}; color: {c['accent']};
}}
QPushButton[kind="tile"] {{ min-height: 60px; font-size: 14px; }}
QPushButton[kind="seg"] {{ padding: 0 2px; font-size: 13px; }}
QPushButton[kind="primary"] {{ border: 1px solid {c['accent']}; color: {c['accent']}; }}
QPushButton[kind="primary"]:pressed {{ color: {c['bg']}; }}
QPushButton[kind="danger"] {{ background: {c['txbg']}; border: 1px solid {c['tx']}; }}
QPushButton[kind="enc"], QPushButton[kind="enc"]:checked {{
    background: {c['enc']}; border: 1px solid {c['enc']}; color: {c['encfg']};
}}
QPushButton[kind="key"] {{ min-height: 30px; font-size: 17px; padding: 0; }}
QLabel[kind="echo"] {{
    font-family: {MONO}; font-size: 15px; color: {c['accent']}; background: {c['panel']};
    border: 1px solid {c['line']}; padding: 2px 8px;
}}
QLabel[kind="enclamp"] {{
    background: {c['enc']}; color: {c['encfg']}; font-weight: 700; border-radius: 2px;
    padding: 0 8px;
}}
QLabel[kind="siglamp"] {{
    border: 1px solid {c['accent']}; color: {c['accent']}; font-weight: 700;
    border-radius: 2px; padding: 0 8px;
}}
QWidget#osk {{ background: {c['bg']}; border: 2px solid {c['accent']}; }}
QPushButton[kind="ptt"] {{ font-size: 20px; font-weight: 700; border: 2px solid {c['line']}; }}
QPushButton[kind="ptt"][tx="true"] {{ background: {c['tx']}; border: 2px solid {c['tx']}; color: {ink(c['tx'])}; }}

QLineEdit, QPlainTextEdit, QComboBox {{
    background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 3px;
    min-height: 42px; padding: 0 8px;
    selection-background-color: {c['accent']}; selection-color: {c['bg']};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border: 1px solid {c['accent']}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {c['line']}; background: {c['bg']}; }}
QPlainTextEdit {{ font-family: {MONO}; font-size: 14px; padding: 6px; }}
QComboBox::drop-down {{ width: 34px; border: none; }}
QComboBox QAbstractItemView {{
    background: {c['panel']}; border: 1px solid {c['accent']}; outline: none;
    selection-background-color: {c['sel']}; selection-color: {c['accent']};
}}
QComboBox QAbstractItemView::item {{ min-height: 44px; padding-left: 8px; }}

QListWidget, QTableWidget {{
    background: {c['panel']}; border: 1px solid {c['line']}; outline: none;
    alternate-background-color: {c['panel2']}; gridline-color: {c['line']};
}}
QListWidget::item {{ min-height: 40px; padding-left: 6px; }}
QListWidget::item:selected, QTableWidget::item:selected {{ background: {c['sel']}; color: {c['accent']}; }}
QListWidget#decodes {{ font-family: {MONO}; font-size: 14px; }}
QListWidget#decodes::item {{ min-height: 28px; padding-left: 4px; }}
QHeaderView::section {{
    background: {c['panel2']}; color: {c['dim']}; border: none;
    border-bottom: 1px solid {c['line']}; padding: 4px; font-size: 11px;
}}
QTableCornerButton::section {{ background: {c['panel2']}; border: none; }}

QScrollBar:vertical {{ width: 26px; background: {c['panel']}; margin: 0; }}
QScrollBar::handle:vertical {{ background: {c['line']}; min-height: 44px; border-radius: 3px; margin: 2px; }}
QScrollBar:horizontal {{ height: 26px; background: {c['panel']}; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {c['line']}; min-width: 44px; border-radius: 3px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QTabWidget::pane {{ border: 1px solid {c['line']}; top: -1px; }}
QTabBar::tab {{
    min-height: 40px; min-width: 56px; background: {c['panel']}; border: 1px solid {c['line']};
    padding: 0 8px; margin-right: 2px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: {c['sel']}; color: {c['accent']}; border-bottom: 2px solid {c['accent']}; }}

QDialog {{ border: 1px solid {c['accent']}; }}
QFrame[kind="banner"] {{ background: {c['panel2']}; border: 1px solid {c['accent']}; border-radius: 3px; }}
QFrame[kind="banner"][level="error"] {{ background: {c['txbg']}; border: 1px solid {c['tx']}; }}
QFrame[kind="strip"] {{ background: {c['panel']}; border-bottom: 1px solid {c['line']}; }}
"""
