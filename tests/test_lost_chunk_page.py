"""A project with lost data does not open on it.

Every copy of one chunk is damaged. When the project opens, a dialog says the
data could not be read and why the project can't open. Close project: no page
is built, the damaged files are untouched and the home screen says why. Start
empty: the damaged chunk is deleted and the project opens. General Information
offers Open anyway instead: nothing is deleted, and the pages read the country
from Bridge Data, its currency and metric units.
"""
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus, SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui import project_window  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402
from three_ps_lcca_gui.gui.components.utils import common_requested_data as crd  # noqa: E402
from test_two_windows_own_project import make_project, pump  # noqa: E402

PID = "proj_inr"


@pytest.fixture
def lost_project(request, tmp_path, monkeypatch):
    """Opens a project whose chunk request.param is damaged; the dialog answer
    is given by the test. Yields (open, damaged files, snackbars shown, dialogs
    as (text, buttons))."""
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    shown = []
    monkeypatch.setattr(project_window.Snackbar, "show_message",
                        lambda parent, message, **kw: shown.append((parent, kw.get("kind"))))
    make_project(PID, "INR", "metric")
    damaged = sorted((base / PID).rglob(f"{request.param}.lcca*"))
    assert damaged
    for f in damaged:
        f.write_bytes(b"not a chunk")

    asked = []

    def answer_with(button):
        def exec_(box):
            asked.append((box.text(), [b.text() for b in box.buttons()]))
            box.clickedButton = lambda: next(
                b for b in box.buttons() if b.text() == button)
        monkeypatch.setattr(project_window.QMessageBox, "exec", exec_)
        manager = ProjectManager()
        manager.open_project(PID)
        return manager

    managers = []

    def open_(button):
        managers.append(answer_with(button))
        return managers[-1]

    yield open_, damaged, shown, asked
    for manager in managers:
        for w in list(manager.windows):
            w.close()
            w.deleteLater()
    QtWidgets.QApplication.processEvents()


@pytest.mark.parametrize("lost_project", ["general_info", "bridge_data"], indirect=True)
def test_close_project_builds_nothing_and_says_why(lost_project):
    open_, damaged, shown, asked = lost_project
    manager = open_("Close project")
    assert pump(30, lambda: asked and not any(w.has_project_loaded() for w in manager.windows))
    assert len(asked) == 1 and str(project_window.FaultCode.CHUNK_LOST) in asked[0][0]
    assert all(not getattr(w, "widget_map", None) for w in manager.windows)
    assert all(f.read_bytes() == b"not a chunk" for f in damaged)
    homes = [w for w in manager.windows if w.isVisible()]
    assert [(p, kind) for p, kind in shown if p in homes and kind == "error"]


@pytest.mark.parametrize("lost_project", ["general_info"], indirect=True)
def test_general_info_open_anyway_keeps_the_files_and_opens(lost_project):
    open_, damaged, shown, asked = lost_project
    manager = open_("Open anyway")
    assert pump(60, lambda: any(w.has_project_loaded() and "Demolition" in w.widget_map
                                for w in manager.windows))
    win = next(w for w in manager.windows if w.has_project_loaded())
    assert len(asked) == 1 and asked[0][1] == ["Open anyway", "Close project"]
    assert all(f.read_bytes() == b"not a chunk" for f in damaged)  # nothing deleted
    c = win.controller
    assert (crd.get_project_country(c), crd.get_currency(c), crd.get_unit_system(c)) == \
        ("India", "INR", "metric")  # from Bridge Data


@pytest.mark.parametrize("lost_project", ["bridge_data", "str_foundation"], indirect=True)
def test_start_empty_deletes_the_lost_chunk_and_opens(lost_project):
    open_, damaged, shown, asked = lost_project
    manager = open_("Start empty")
    assert pump(60, lambda: any(w.has_project_loaded() and "Demolition" in w.widget_map
                                for w in manager.windows))
    win = next(w for w in manager.windows if w.has_project_loaded())
    assert len(asked) == 1
    assert win.controller.engine.read_chunk(damaged[0].name.split(".")[0])["status"] \
        is ChunkStatus.MISSING
    assert not any(f.exists() for f in damaged)
