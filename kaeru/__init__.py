from __future__ import annotations

try:
    from aqt import mw
except ImportError:  # running tests without the Anki GUI
    mw = None

if mw is not None:
    from . import gui

    gui.setup()
