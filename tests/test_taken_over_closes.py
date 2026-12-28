"""A window whose project was taken over closes it.

Another window or computer opens the project with Open anyway
(SafeChunkEngine.reset_access). At its next save this window's engine finds
the lock gone, stops saving and reports PROJECT_TAKEN_OVER. The window then
closes the project and a home window shows the error; it no longer stays open
on a project it can't read or save.
"""
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui import project_window  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402
from test_two_windows_own_project import make_project, pump  # noqa: E402

PID = "proj_inr"


def test_taken_over_window_closes_its_project(tmp_path, monkeypatch):
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    shown = []
    monkeypatch.setattr(project_window.Snackbar, "show_message",
                        lambda parent, message, **kw: shown.append((parent, kw.get("kind"))))
    make_project(PID, "INR", "metric")
    manager = ProjectManager()
    manager.open_project(PID)
    assert pump(60, lambda: any(w.project_id == PID and w.has_project_loaded()
                                for w in manager.windows))
    win = next(w for w in manager.windows if w.project_id == PID)

    other, status = SafeChunkEngine.reset_access(PID)  # Open anyway, elsewhere
    assert status == "SUCCESS"
    try:
        engine = win.controller.engine
        engine.stage_update({"v": 1}, "bridge_data")
        engine.force_sync()  # finds the lock gone: PROJECT_TAKEN_OVER
        assert pump(10, lambda: win not in manager.windows)

        homes = [w for w in manager.windows if not w.has_project_loaded()]
        assert len(homes) == 1
        assert shown == [(homes[0], "error")]
        assert other.read_chunk("bridge_data")["data"] == {"project_country": "India",
                                                           "bridge_name": "proj_inr bridge"}
    finally:
        other.detach()
        for w in list(manager.windows):
            w.close()
            w.deleteLater()
        QtWidgets.QApplication.processEvents()
