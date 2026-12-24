"""An analysed project is checked and calculated again when it reopens.

The project was analysed: its comparison cache holds the results and
fit_for_comparison is True. Its inputs then change (edited files, Start empty
after lost data, a chunk recovered from its backup). Reopening used to
calculate without the checks and never save the result, so Comparison and
Home kept the old numbers. Now reopening does what Calculate does: inputs
that fail the checks or a calculation that fails unlock the project and
remove the cache; a calculation that succeeds saves the fresh results and
locks it. Showing a saved state again writes nothing.
"""
from pathlib import Path

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QObject, Signal  # noqa: E402

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus, SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui.components.outputs import outputs_page  # noqa: E402
from three_ps_lcca_gui.gui.components.outputs.comparison_page import _read_cache_from_disk  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402
from test_two_windows_own_project import make_project, pump  # noqa: E402

PID = "proj_inr"
OLD = {"is_valid": True, "currency": "OLD", "all_data": {}, "lcc_breakdown": {},
       "results": {"old": True}}


def analysed_project():
    """make_project, then analysed: an old comparison cache and the flag set."""
    make_project(PID, "INR", "metric")
    eng, status = SafeChunkEngine.open(PID)
    assert status == "SUCCESS"
    eng.stage_update(OLD, outputs_page.CHUNK_COMPARISON)
    eng.force_sync()
    eng.write_user_meta("fit_for_comparison", True)
    eng.detach()


def fit_flag():
    return SafeChunkEngine.get_project_info(PID)["user_meta"].get("fit_for_comparison")


@pytest.fixture
def reopen(tmp_path, monkeypatch):
    """Yields open_(): opens the analysed project and returns its window once
    the reopen check has finished."""
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    analysed_project()
    managers = []

    def open_():
        manager = ProjectManager()
        managers.append(manager)
        manager.open_project(PID)
        assert pump(60, lambda: any(w.has_project_loaded() and "Demolition" in w.widget_map
                                    for w in manager.windows))
        win = next(w for w in manager.windows if w.has_project_loaded())
        assert pump(30, lambda: win.outputs_page._current_status
                    in ("issues", "calc_error", "done"))
        return win

    yield open_
    for manager in managers:
        for w in list(manager.windows):
            w.close()
            w.deleteLater()
    QtWidgets.QApplication.processEvents()


def fake_calculation(monkeypatch, fail):
    """Validation passes and the calculation gives {"fresh": True}, or fails."""
    class Worker(QObject):
        finished = Signal(object, object, object)
        errored = Signal(object, str)

        def __init__(self, all_data):
            super().__init__()
            self.all_data = all_data

        def cancel(self):
            pass

        def run(self):
            if fail:
                self.errored.emit(ValueError("core failed"), "")
            else:
                self.finished.emit({"fresh": True}, self.all_data, {})

    checked = []

    def run_validation(self):
        checked.append(True)
        self.show_success()
        self.run_calculation()

    def shown(self, results):
        self._current_status = "done"

    monkeypatch.setattr(outputs_page, "_LCCAWorker", Worker)
    monkeypatch.setattr(outputs_page.OutputsPage, "run_validation", run_validation)
    monkeypatch.setattr(outputs_page.OutputsPage, "_show_calculation_success", shown)
    return checked


def test_inputs_that_fail_the_checks_unlock_and_remove_the_cache(reopen):
    win = reopen()  # make_project's inputs are incomplete: the checks fail
    assert win.outputs_page._current_status == "issues"
    assert not win.btn_lock.isChecked()
    assert win.controller.engine.read_chunk(outputs_page.CHUNK_COMPARISON)["status"] \
        is ChunkStatus.MISSING
    assert fit_flag() is False


def test_a_good_run_saves_the_fresh_results_and_locks(reopen, monkeypatch):
    checked = fake_calculation(monkeypatch, fail=False)
    win = reopen()
    assert checked == [True]  # the checks ran
    assert win.btn_lock.isChecked()
    cache = win.controller.get_chunk(outputs_page.CHUNK_COMPARISON)
    assert cache["results"] == {"fresh": True}
    assert cache["currency"] == "INR"
    assert cache["all_data"]["general_info"]["project_currency"] == "INR"
    assert fit_flag() is True


def closed(win):
    """Closes the window and returns the project folder once it is closed."""
    path = Path(win.controller.engine.project_path)
    win.close()
    assert pump(30, lambda: not (path / ".lock").exists())
    return path


@pytest.mark.parametrize("change", [None, "edit", "lose"])
def test_comparison_uses_the_cache_only_while_the_inputs_are_unchanged(reopen, monkeypatch, change):
    fake_calculation(monkeypatch, fail=False)
    path = closed(reopen())
    if change == "edit":  # someone edits the inputs while the project is closed
        eng, status = SafeChunkEngine.open(PID)
        assert status == "SUCCESS"
        eng.stage_update({"project_country": "Nepal"}, "bridge_data")
        eng.force_sync()
        eng.detach()
    elif change == "lose":
        for f in path.rglob("bridge_data.lcca*"):
            f.write_bytes(b"not a chunk")
    cache = _read_cache_from_disk(path.parent, PID)
    if change is None:
        assert cache["results"] == {"fresh": True}
    else:
        assert cache == {}  # stale or unreadable: not valid to compare


def test_a_cache_without_a_fingerprint_is_not_used(reopen, tmp_path):
    # analysed_project's cache has none, as no calculation made it
    assert _read_cache_from_disk(tmp_path / "projects", PID) == {}


def test_a_failed_calculation_unlocks_and_removes_the_cache(reopen, monkeypatch):
    fake_calculation(monkeypatch, fail=True)
    win = reopen()
    assert win.outputs_page._current_status == "calc_error"
    assert not win.btn_lock.isChecked()
    assert win.controller.engine.read_chunk(outputs_page.CHUNK_COMPARISON)["status"] \
        is ChunkStatus.MISSING
    assert fit_flag() is False


def test_showing_a_saved_state_again_writes_nothing(reopen, monkeypatch):
    win = reopen()
    assert win.outputs_page._current_status == "issues"
    staged = []
    monkeypatch.setattr(win.controller.engine, "stage_update",
                        lambda *a, **k: staged.append((a, k)))
    win.outputs_page.on_refresh()
    assert win.outputs_page._current_status == "issues"
    assert staged == []
