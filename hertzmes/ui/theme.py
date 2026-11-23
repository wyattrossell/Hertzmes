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
}

MONO = '"Consolas", "Cascadia Mono", "Courier New", monospace'
SANS = '"Bahnschrift", "Segoe UI", "Arial", sans-serif'


def colors(name: str) -> dict[str, str]:
    return THEMES.get(name, THEMES["tactical"])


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
QPushButton[kind="tile"] {{ min-height: 72px; font-size: 15px; }}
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
QPushButton[kind="ptt"][tx="true"] {{ background: {c['tx']}; border: 2px solid {c['tx']}; color: #000000; }}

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
