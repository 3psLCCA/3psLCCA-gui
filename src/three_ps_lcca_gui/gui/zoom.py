"""App-wide zoom with Qt's own scale factor (QT_SCALE_FACTOR).

Set in Settings > Appearance > Zoom. Everything scales: text, icons,
spacing and borders. Qt reads the factor only when the app
starts, so a new zoom shows after a restart.
"""

STEPS = (0.8, 0.9, 1.0, 1.1, 1.25, 1.5)
_PREF = "ui_zoom"

_factor = 1.0  # the factor this session started with


def _read(default: str) -> float:
    """The saved factor; a value not in STEPS is reset to 1.0 in the db."""
    try:
        import three_ps_lcca_gui.core.start_manager as sm

        raw = sm.get_pref(_PREF, default)
        for s in STEPS:
            if raw == str(s):
                return s
        sm.set_pref(_PREF, "1.0")
        return 1.0
    except Exception:
        return _factor


def load() -> float:
    """The saved factor. Call before QApplication is created."""
    global _factor
    _factor = _read("1.0")
    return _factor


def saved() -> float:
    """The saved factor (shows after the next start)."""
    return _read(str(_factor))


def save(f: float) -> None:
    try:
        import three_ps_lcca_gui.core.start_manager as sm

        sm.set_pref(_PREF, str(f))
    except Exception:
        pass


def label(f: float) -> str:
    return f"{round(f * 100)}%"
