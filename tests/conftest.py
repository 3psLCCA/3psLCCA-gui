import os

import pytest


@pytest.fixture(autouse=True)
def _preserve_path(monkeypatch):
    """Keep launcher._ensure_conda_path() from leaking PATH edits between tests."""
    if "PATH" in os.environ:
        monkeypatch.setenv("PATH", os.environ["PATH"])
    else:
        monkeypatch.delenv("PATH", raising=False)


@pytest.fixture(autouse=True)
def _no_reporter_window(request, monkeypatch):
    """A failed session opens the reporter window, or a message box when that
    cannot be shown; tests must never open a real window. Tests marked
    real_reporter keep the real functions (and stub what they need)."""
    try:
        from three_ps_lcca_gui import launcher
    except Exception:
        return
    launcher._ENDING.clear()
    if request.node.get_closest_marker("real_reporter"):
        return
    monkeypatch.setattr(launcher, "_open_reporter", lambda *a, **k: False)
    monkeypatch.setattr(launcher, "_show_failure_dialog", lambda text, folder: None)


def pytest_configure(config):
    config.addinivalue_line("markers",
                            "real_reporter: do not stub the reporter window or the dialog")
