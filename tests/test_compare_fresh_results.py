"""Compare uses only fresh results and never shows an older window.

Home's Compare and History's re-run read each project's comparison cache. A
project whose inputs no longer match its analysis is left out: a red snackbar
that stays asks the user to open it and run Calculate. Nothing is written, so
the next Compare checks it the same way. A window already open for the same
projects is closed (its threads end first) and built again from the caches as
they are now.
"""
import json
import threading
from types import SimpleNamespace

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QThread, Signal  # noqa: E402

from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui.components import history_tab  # noqa: E402
from three_ps_lcca_gui.gui.components.home_page import HomePage  # noqa: E402
from three_ps_lcca_gui.gui.components.outputs import comparison_page  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.common_requested_data import input_fingerprint  # noqa: E402
from test_two_windows_own_project import make_project, pump  # noqa: E402

REAL_WINDOW = comparison_page.ComparisonResultWindow

PIDS = ["proj_a", "proj_b", "proj_c"]
NAMES = ["Bridge A", "Bridge B", "Bridge C"]


def analyse(pid, results):
    """A closed project with a valid cache whose fingerprint matches its inputs."""
    eng, status = SafeChunkEngine.open(pid)
    assert status == "SUCCESS"
    eng.stage_update({"is_valid": True, "currency": "INR", "all_data": {},
                      "lcc_breakdown": {}, "results": results,
                      "input_fingerprint": input_fingerprint(eng.project_path)},
                     comparison_page.CHUNK_COMPARISON)
    eng.force_sync()
    eng.detach()


def edit_inputs(pid):
    """Someone edits a project's inputs after it was analysed."""
    eng, status = SafeChunkEngine.open(pid)
    assert status == "SUCCESS"
    eng.stage_update({"project_country": "Nepal"}, "bridge_data")
    eng.force_sync()
    eng.detach()


class FakeWindow:
    """Stands in for ComparisonResultWindow: no workers, no core."""
    def __init__(self, pids, names, caches, override_ap, currency_settings=None):
        self.pids, self.names, self.caches = pids, names, caches
        self.closed = self.shown = False
        self.currency_settings_changed = SimpleNamespace(connect=lambda slot: None)

    def show(self):
        self.shown = True

    def close(self):
        self.closed = True


def home_compare(windows, parent):
    """Runs Home's Compare for all PIDS on a stand-in Home page."""
    selected = SimpleNamespace(_comp_selected=list(PIDS))  # Home clears it after
    home = SimpleNamespace(
        grid_list=SimpleNamespace(itemDelegate=lambda: selected,
                                  viewport=lambda: SimpleNamespace(update=lambda: None)),
        _comp_fab=SimpleNamespace(hide=lambda: None),
        manager=SimpleNamespace(is_project_open=lambda pid: False),
        _all_projects=SafeChunkEngine.list_all_projects(),  # as Home lists them
        _open_windows=windows,
        _refresh_history_count=lambda: None,
        _home_content_stack=SimpleNamespace(currentIndex=lambda: 0),
    )
    # the snackbar is faked, so its parent is never used as a widget
    HomePage._on_home_compare_clicked(home)


def history_rerun(windows, parent):
    history_tab._do_rerun({"project_ids": PIDS, "analysis_period": 0},  # names: version files
                          picker_panel=SimpleNamespace(_open_windows=windows),
                          parent_widget=parent)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    for pid, name in zip(PIDS, NAMES):
        make_project(pid, "INR", "metric", name)
        analyse(pid, {pid: 1})
    snacks = []
    monkeypatch.setattr(comparison_page.Snackbar, "show_message",
                        classmethod(lambda cls, parent, text, **kw: snacks.append((text, kw))))
    monkeypatch.setattr(comparison_page, "ComparisonResultWindow", FakeWindow)
    # Home records each comparison in the app's history: not in a test
    monkeypatch.setattr(comparison_page._sm, "add_comparison", lambda *a, **k: 1)
    return base, snacks, QtWidgets.QWidget()


@pytest.mark.parametrize("compare", [home_compare, history_rerun])
def test_fresh_projects_open_with_no_snackbar(setup, compare):
    base, snacks, parent = setup
    windows = {}
    compare(windows, parent)
    win = windows[frozenset(PIDS)]
    assert win.pids == PIDS and win.names == NAMES and win.shown
    assert snacks == []


@pytest.mark.parametrize("compare", [home_compare, history_rerun])
def test_a_project_with_changed_inputs_is_left_out_and_nothing_is_written(setup, compare):
    base, snacks, parent = setup
    edit_inputs("proj_b")
    files = {p: p.read_bytes() for p in (base / "proj_b").rglob("*") if p.is_file()}
    windows = {}
    compare(windows, parent)
    win = windows[frozenset(["proj_a", "proj_c"])]
    assert win.pids == ["proj_a", "proj_c"] and win.names == ["Bridge A", "Bridge C"]
    assert len(snacks) == 1
    text, kw = snacks[0]
    assert "Bridge B" in text and "Bridge A" not in text
    assert kw == {"timeout_ms": 0, "kind": "error"}
    # read only: nothing in the project changes, so the next Compare checks it again
    assert {p: p.read_bytes() for p in (base / "proj_b").rglob("*") if p.is_file()} == files
    compare(windows, parent)
    assert len(snacks) == 2


@pytest.mark.parametrize("compare", [home_compare, history_rerun])
def test_fewer_than_two_fresh_projects_open_nothing(setup, compare):
    base, snacks, parent = setup
    edit_inputs("proj_a")
    edit_inputs("proj_b")
    windows = {}
    compare(windows, parent)
    assert windows == {}
    assert len(snacks) == 1
    assert "Bridge A" in snacks[0][0] and "Bridge B" in snacks[0][0]
    assert "at least two" in snacks[0][0]  # says why nothing opened


@pytest.mark.parametrize("compare", [home_compare, history_rerun])
def test_compare_again_closes_the_old_window_and_builds_a_new_one(setup, compare):
    base, snacks, parent = setup
    windows = {}
    compare(windows, parent)
    first = windows[frozenset(PIDS)]
    analyse("proj_a", {"proj_a": 2})  # calculated again since
    compare(windows, parent)
    second = windows[frozenset(PIDS)]
    assert first.closed and second is not first and second.shown
    assert second.caches["proj_a"]["results"] == {"proj_a": 2}


def test_closing_a_comparison_window_ends_its_threads(monkeypatch):
    """Compare again drops the old window after closing it: a thread still
    running then would crash the app, so close cancels and waits for each."""
    release = threading.Event()
    workers = []

    class SlowWorker(QThread):
        finished = Signal(str, object)
        errored = Signal(str, str)

        def __init__(self, pid, all_data, ap):
            super().__init__()
            workers.append(self)

        def cancel(self):
            release.set()

        def run(self):
            release.wait(10)

    monkeypatch.setattr(comparison_page, "_ComparisonWorker", SlowWorker)
    cache = {"is_valid": True, "currency": "INR", "all_data": {}, "results": {}}
    win = REAL_WINDOW(pids=["p1", "p2"], names=["One", "Two"],
                      caches={"p1": cache, "p2": cache}, override_ap=0)
    assert pump(5, lambda: len(workers) == 2 and all(w.isRunning() for w in workers))
    win.close()
    assert all(w.isFinished() for w in workers)
    win.deleteLater()


def mark_crashed(base, pid):
    """The last session of a project did not close cleanly."""
    vf = base / pid / "version.json"
    data = json.loads(vf.read_text(encoding="utf-8"))
    data["clean_close"] = False
    vf.write_text(json.dumps(data), encoding="utf-8")


def damage_version(base, pid):
    """version.json can't be read."""
    (base / pid / "version.json").write_text("{not json", encoding="utf-8")


def test_project_status(setup):
    base, snacks, parent = setup
    mark_crashed(base, "proj_b")
    damage_version(base, "proj_c")
    status = SafeChunkEngine.project_status
    assert [status(base / p) for p in PIDS] == ["ok", "crashed", "corrupted"]
    # an open project has clean_close False on disk: it shows as locked
    eng, st = SafeChunkEngine.open("proj_a")
    assert st == "SUCCESS"
    assert status(base / "proj_a") == "locked"
    eng.detach()
    assert status(base / "proj_a") == "ok"
    by_id = {p["project_id"]: p["status"] for p in SafeChunkEngine.list_all_projects()}
    assert by_id == {"proj_a": "ok", "proj_b": "crashed", "proj_c": "corrupted"}
    # the info dialog shows the same status
    assert {p: SafeChunkEngine.get_project_info(p)["status"] for p in PIDS} == by_id


@pytest.mark.parametrize("compare", [home_compare, history_rerun])
@pytest.mark.parametrize("break_it", [mark_crashed, damage_version])
def test_a_crashed_or_damaged_project_is_left_out_though_its_inputs_match(setup, compare, break_it):
    base, snacks, parent = setup
    break_it(base, "proj_b")
    files = {p: p.read_bytes() for p in (base / "proj_b").rglob("*") if p.is_file()}
    windows = {}
    compare(windows, parent)
    win = windows[frozenset(["proj_a", "proj_c"])]
    assert win.pids == ["proj_a", "proj_c"]
    # a damaged version file holds no name: the project shows its ID
    shown = "proj_b" if break_it is damage_version else "Bridge B"
    assert len(snacks) == 1 and shown in snacks[0][0]
    assert {p: p.read_bytes() for p in (base / "proj_b").rglob("*") if p.is_file()} == files


def test_history_shows_and_reruns_with_the_names_in_the_version_files(setup):
    """History keeps only project IDs: after a rename its title, its card and
    a re-run all show the new name."""
    base, snacks, parent = setup
    eng, status = SafeChunkEngine.open("proj_a")
    assert status == "SUCCESS"
    eng.rename("Bridge A2")
    eng.detach()
    renamed = ["Bridge A2", "Bridge B", "Bridge C"]

    windows = {}
    history_rerun(windows, parent)
    assert windows[frozenset(PIDS)].names == renamed

    projects = SafeChunkEngine.list_all_projects(str(base))
    entry = history_tab.with_current_names({"project_ids": PIDS, "label": ""}, projects)
    assert entry["project_names"] == renamed
    assert entry["title"] == "  ·  ".join(renamed)
    own = history_tab.with_current_names({"project_ids": PIDS, "label": "Mine"}, projects)
    assert own["title"] == "Mine"  # the user's own title is kept
    gone = history_tab.with_current_names({"project_ids": ["proj_gone"], "label": ""}, projects)
    assert gone["project_names"] == ["proj_gone"]  # no version file left: its ID
