import pytest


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
