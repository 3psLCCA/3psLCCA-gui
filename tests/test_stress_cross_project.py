"""Stress test: several projects open at once never get each other's data.

Three projects (P1, P2, P3) with a different value in every field are opened
in their own windows, as the app does it, and worked on in turns: edits
through the pages, a rename, calculations started together, report data,
close and reopen in another order, a duplicate, a comparison and History.
After every step each project is read back through its own window
(common_requested_data with the window's controller) and from its files on
disk, and checked against what that project alone must hold. Reads that only
look at projects (Home's list, project info, History) must write nothing.

Everything is in tmp_path: the projects folder, and user.db beside it.
"""
import base64
import copy
import hashlib
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QObject, Signal  # noqa: E402

import three_ps_lcca_gui.core.start_manager as sm  # noqa: E402
from three_ps_lcca_gui.code_to_latex.pdf_generation_v3.sections.title_page import title_page  # noqa: E402
from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus, FaultCode, SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui import error_handler  # noqa: E402
from three_ps_lcca_gui.gui.components import history_tab, home_page  # noqa: E402
from three_ps_lcca_gui.gui.components.home_page import HomePage  # noqa: E402
from three_ps_lcca_gui.gui.components.outputs import comparison_page, outputs_page  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets.defaults import STRUCTURE_DEFAULTS  # noqa: E402
from three_ps_lcca_gui.gui.components.utils import common_requested_data as crd  # noqa: E402
from three_ps_lcca_gui.gui.components.utils import export_file as export_file_mod  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(seconds, until):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        APP.processEvents()
        if until():
            return True
        time.sleep(0.02)
    return until()


def logo(pid):
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + pid.encode()).decode()


def material(name):
    return {"values": {"material_name": name, "quantity": 1.0, "rate": 1.0, "unit": "cum"},
            "meta": {"source": "manual"}, "state": {"in_trash": False}}


# what each project holds when made; the steps change some of it
START = {
    "stress_p1": dict(name="Alpha Bridge", country="India", currency="INR", units="metric",
                      sor="custom::DB_P1", span=11.0, discount=6.1),
    "stress_p2": dict(name="Beta Bridge", country="United States", currency="USD",
                      units="imperial", sor="custom::DB_P2", span=22.0, discount=6.2),
    "stress_p3": dict(name="Gamma Bridge", country="Germany", currency="EUR", units="metric",
                      sor="", span=33.0, discount=6.3),
}
P1, P2, P3 = START


def make_project(pid):
    s = START[pid]
    eng, status = SafeChunkEngine.new(pid, display_name=s["name"])
    assert status == "SUCCESS" and eng.project_id == pid
    eng.stage_update({"project_country": s["country"], "project_currency": s["currency"],
                      "unit_system": s["units"], "agency_logo": logo(pid),
                      "agency_name": f"Agency {pid}", "sor_database": s["sor"]},
                     "general_info")
    eng.stage_update({"project_country": s["country"], "bridge_name": f"{pid} bridge",
                      "span": s["span"]}, "bridge_data")
    eng.stage_update({"discount_rate": s["discount"]}, "financial_data")
    eng.stage_update(copy.deepcopy(STRUCTURE_DEFAULTS), "str_component_registry")
    eng.stage_update({"Piles": [material(f"{pid} pile")],
                      f"ONLY_IN_{pid}": [material(f"{pid} only")]}, "str_foundation")
    eng.force_sync()
    eng.detach()


def expected(pid):
    """What pid must hold now: START plus the edits made so far (Expect.edits)."""
    s = START[pid]
    e = {"name": s["name"], "country": s["country"], "currency": s["currency"],
         "units": s["units"], "sor": s["sor"], "span": s["span"], "discount": s["discount"],
         "bridge_name": f"{pid} bridge", "project_code": None, "agency_name": f"Agency {pid}",
         "logo": logo(pid), "foundation": {"Piles": [f"{pid} pile"],
                                           f"ONLY_IN_{pid}": [f"{pid} only"]}}
    return e


class World:
    """The app's ProjectManager on a tmp projects folder, and what each
    project must hold (self.expect)."""

    def __init__(self, base):
        self.base = base
        self.manager = ProjectManager()
        self.expect = {pid: expected(pid) for pid in START}

    def window(self, pid):
        return next(w for w in self.manager.windows if w.project_id == pid)

    def open(self, pid):
        self.manager.open_project(pid)
        assert pump(60, lambda: any(w.project_id == pid and "Demolition" in getattr(w, "widget_map", {})
                                    and w.main_stack.currentWidget() is getattr(w, "project_widget", None)
                                    for w in self.manager.windows)), f"{pid} did not open"
        win = self.window(pid)
        pump(0.3, lambda: False)  # the pages load on the next ticks
        return win

    def close(self, pid):
        win = self.window(pid)
        win.close()
        assert pump(10, lambda: win not in self.manager.windows)

    def open_pids(self):
        return [w.project_id for w in self.manager.windows if w.project_id]

    # ── checks ────────────────────────────────────────────────────────────
    def check_window(self, pid):
        """The window reads only its own project (app read paths and pages)."""
        e, win = self.expect[pid], self.window(pid)
        ctrl = win.controller
        assert ctrl.engine.project_id == pid and ctrl.engine.project_path.name == pid
        assert crd.get_project_name(ctrl) == e["name"]
        assert crd.get_currency(ctrl) == e["currency"]
        assert crd.get_unit_system(ctrl) == e["units"]
        assert crd.get_project_country(ctrl) == e["country"]
        gi = crd.get_general_info(ctrl)
        assert gi["agency_logo"] == e["logo"] and gi["agency_name"] == e["agency_name"]
        assert gi.get("sor_database", "") == e["sor"]
        if e["project_code"] is not None:
            assert gi["project_code"] == e["project_code"]
        bd = crd.get_bridge_data(ctrl)
        assert bd["bridge_name"] == e["bridge_name"] and bd["span"] == e["span"]
        assert crd.get_financial_data(ctrl)["discount_rate"] == e["discount"]
        found = crd.get_chunk(ctrl, "str_foundation")
        assert {c: [i["values"]["material_name"] for i in items] for c, items in found.items()} \
            == e["foundation"]
        # the pages show this project
        gpage = win.widget_map["General Information"]
        assert gpage.project_name.text() == e["name"]
        assert gpage.project_currency.text() == e["currency"]
        assert gpage.agency_name.text() == e["agency_name"]
        assert gpage.sor_database.currentData() == e["sor"]
        assert win.widget_map["Bridge Data"].bridge_name.text() == e["bridge_name"]
        assert win.windowTitle() == f"3psLCCA - {e['name']}"

    def check_disk(self, pid):
        """The project's files hold only its own data (wal.log first, as a
        closed read does)."""
        e, path = self.expect[pid], self.base / pid
        read = lambda name: SafeChunkEngine.read_closed_chunk(path, name)["data"]  # noqa: E731
        assert SafeChunkEngine._read_admin(path / "version.json")["display_name"] == e["name"]
        gi = read("general_info")
        assert (gi["project_country"], gi["project_currency"], gi["unit_system"]) \
            == (e["country"], e["currency"], e["units"])
        assert gi["agency_logo"] == e["logo"] and gi["agency_name"] == e["agency_name"]
        assert gi.get("sor_database", "") == e["sor"]
        assert "project_name" not in gi
        if e["project_code"] is not None:
            assert gi["project_code"] == e["project_code"]
        bd = read("bridge_data")
        assert bd["bridge_name"] == e["bridge_name"] and bd["span"] == e["span"]
        assert read("financial_data")["discount_rate"] == e["discount"]
        found = read("str_foundation")
        assert {c: [i["values"]["material_name"] for i in items] for c, items in found.items()} \
            == e["foundation"]

    def check_all(self):
        for pid in self.expect:
            if (self.base / pid).exists():
                self.check_disk(pid)
        for pid in self.open_pids():
            self.check_window(pid)
        # every Home list shows each project's own name
        names = {pid: e["name"] for pid, e in self.expect.items() if (self.base / pid).exists()}
        for win in self.manager.windows:
            win.home_widget.refresh_project_list()
            listed = {p["project_id"]: p["display_name"] for p in win.home_widget._all_projects}
            assert {p: listed.get(p) for p in names} == names


def snapshot(base):
    """Every file under the projects folder: (size, mtime, sha256)."""
    out = {}
    for f in sorted(base.rglob("*")):
        if f.is_file():
            st = f.stat()
            out[str(f.relative_to(base))] = (st.st_size, st.st_mtime_ns,
                                            hashlib.sha256(f.read_bytes()).hexdigest())
    return out


class _Worker(QObject):
    """The calculation, faked: its result names the bridge and currency it was given."""
    finished = Signal(object, object, object)
    errored = Signal(object, str)

    def __init__(self, all_data):
        super().__init__()
        self.all_data = all_data

    def cancel(self):
        pass

    def run(self):
        bd = self.all_data["bridge_data"]
        gi = self.all_data["general_info"]
        self.finished.emit({"pid_marker": bd["bridge_name"],
                            "currency_marker": gi["project_currency"]}, self.all_data, {})


@pytest.fixture
def world(tmp_path, monkeypatch):
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    monkeypatch.setattr(SafeChunkEngine, "PROJECTS_DIR", None)
    # user.db (recent, pinned, History, custom databases) is beside the tmp projects folder
    assert Path(sm.get_user_db_path()).resolve().is_relative_to(tmp_path.resolve())
    # no dialog may block: every answer is recorded
    asked = []
    for name in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name,
                            staticmethod(lambda *a, _n=name, **k: asked.append(_n)
                                         or QtWidgets.QMessageBox.Ok))
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: asked.append("exec") or 0)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", staticmethod(lambda *a, **k: ("", False)))
    # Calculate: the checks pass, the faked core gives a result naming its inputs
    monkeypatch.setattr(outputs_page, "_LCCAWorker", _Worker)

    def run_validation(self):
        self.show_success()
        self.run_calculation()

    def shown(self, results):
        self._current_status, self._has_results, self._last_results = "done", True, results
    monkeypatch.setattr(outputs_page.OutputsPage, "run_validation", run_validation)
    monkeypatch.setattr(outputs_page.OutputsPage, "_show_calculation_success", shown)
    for pid in START:
        make_project(pid)
    w = World(base)
    w.asked = asked
    w.manager.open_project()  # Home, as at start
    yield w
    for win in list(w.manager.windows):
        win.close()
        win.deleteLater()
    APP.processEvents()


def edit_field(win, page_name, key, text):
    """The user types text into a field of a page: the page saves it."""
    widget = getattr(win.widget_map[page_name], key)
    widget.setText(text)


def test_projects_open_together_keep_their_own_data(world, monkeypatch):
    w = world
    # 2. open P1, P2, P3
    for pid in (P1, P2, P3):
        w.open(pid)
        w.check_all()

    # 3. edits in turns through the pages
    for pid, page, key, text in ((P2, "Bridge Data", "bridge_name", "P2 edited"),
                                 (P1, "Bridge Data", "bridge_name", "P1 edited"),
                                 (P1, "General Information", "project_code", "CODE-P1"),
                                 (P2, "General Information", "project_code", "CODE-P2")):
        edit_field(w.window(pid), page, key, text)
        w.expect[pid]["bridge_name" if key == "bridge_name" else "project_code"] = text
        w.check_all()

    # 4. rename P2 in its own window
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText",
                        staticmethod(lambda *a, **k: ("Beta Renamed", True)))
    w.window(P2)._rename_project()
    w.expect[P2]["name"] = "Beta Renamed"
    pump(0.5, lambda: False)
    w.check_all()
    for pid in (P1, P3):
        assert "Beta Renamed" not in title_page(w.window(pid).controller, "Bill of Quantities")
    assert "Beta Renamed" in title_page(w.window(P2).controller, "Bill of Quantities")

    # 5. Calculate in all three, started before any finishes
    for pid in (P1, P2, P3):
        w.window(pid)._run_calculate()
    assert pump(30, lambda: all(w.window(p).outputs_page._current_status == "done"
                                for p in (P1, P2, P3)))
    pump(0.5, lambda: False)
    for pid in (P1, P2, P3):
        e, op = w.expect[pid], w.window(pid).outputs_page
        assert op._last_results == {"pid_marker": e["bridge_name"], "currency_marker": e["currency"]}
        cache = SafeChunkEngine.read_closed_chunk(w.base / pid, "comparison_cache")["data"]
        assert cache["currency"] == e["currency"]
        assert cache["all_data"]["bridge_data"]["bridge_name"] == e["bridge_name"]
        assert cache["all_data"]["general_info"]["agency_logo"] == e["logo"]
        assert cache["results"]["pid_marker"] == e["bridge_name"]
        assert cache["input_fingerprint"] == crd.input_fingerprint(w.base / pid)
        assert SafeChunkEngine.get_project_info(pid)["user_meta"]["fit_for_comparison"] is True
        # the data a report is built from
        report = op._build_export_dict()
        assert report["project_name"] == e["name"]
        others = [w.expect[o]["name"] for o in (P1, P2, P3) if o != pid]
        page = title_page(w.window(pid).controller, "Life Cycle Cost Analysis")
        assert e["name"] in page and not any(o in page for o in others)
        assert op.get_export_data()["currency"] == e["currency"]
        assert op.get_export_data()["all_data"]["bridge_data"]["bridge_name"] == e["bridge_name"]
    w.check_all()

    # 6. close P3, duplicate it from P1's Home, open the copy and edit it
    w.close(P3)
    home = w.window(P1).home_widget
    home._duplicate_project(P3, w.expect[P3]["name"])  # opens P3 to read it (version.json is rewritten)
    before_p3 = snapshot(w.base / P3)
    copies = [p for p in SafeChunkEngine.list_all_projects()
              if p["display_name"] == "Gamma Bridge - Copy"]
    assert len(copies) == 1
    dup = copies[0]["project_id"]
    assert dup not in START
    START[dup] = START[P3]  # same data, own ID and name
    try:
        w.expect[dup] = dict(w.expect[P3], name="Gamma Bridge - Copy")
        assert SafeChunkEngine.read_closed_chunk(w.base / dup, "comparison_cache")["status"] \
            is ChunkStatus.MISSING
        assert not SafeChunkEngine.get_project_info(dup)["user_meta"].get("fit_for_comparison")
        w.open(dup)
        w.check_all()
        edit_field(w.window(dup), "Bridge Data", "bridge_name", "Copy edited")
        w.expect[dup]["bridge_name"] = "Copy edited"
        w.window(dup).controller.engine.force_sync()
        w.check_all()
        assert snapshot(w.base / P3) == before_p3  # editing the copy leaves the source untouched

        # 7. reopen P3 beside P1, P2 and the copy
        w.open(P3)  # analysed: it calculates again on open (faked), with its own data
        assert pump(30, lambda: w.window(P3).outputs_page._current_status == "done")
        assert w.window(P3).outputs_page._last_results["pid_marker"] == "stress_p3 bridge"
        w.check_all()

        # 8. close all but Home, compare P1, P2, P3 and check History
        for pid in (P2, dup, P3):
            w.close(pid)
        w.window(P1)._close_project()  # Project > Close: a Home window replaces it
        assert pump(10, lambda: not w.open_pids())
        home = w.manager.windows[0].home_widget
        made = []

        class FakeResultWindow:
            def __init__(self, pids, names, caches, override_ap, currency_settings=None):
                made.append(dict(pids=pids, names=names, caches=caches))
                from types import SimpleNamespace
                self.currency_settings_changed = SimpleNamespace(connect=lambda slot: None)

            def show(self):
                pass

            def close(self):
                pass
        monkeypatch.setattr(comparison_page, "ComparisonResultWindow", FakeResultWindow)
        home.refresh_project_list()
        home.grid_list.itemDelegate()._comp_selected.clear()
        for pid in (P1, P2, P3):
            home.grid_list.itemDelegate()._comp_selected.add(pid)
        HomePage._on_home_compare_clicked(home)
        assert len(made) == 1
        got = made[0]
        assert dict(zip(got["pids"], got["names"])) == {p: w.expect[p]["name"] for p in (P1, P2, P3)}
        for pid in (P1, P2, P3):
            cache = got["caches"][pid]
            assert cache["all_data"]["bridge_data"]["bridge_name"] == w.expect[pid]["bridge_name"]
            assert cache["currency"] == w.expect[pid]["currency"]
        hist = sm.get_comparison_history()
        assert [sorted(h["project_ids"]) for h in hist] == [sorted([P1, P2, P3])]
        entry = history_tab.with_current_names(hist[0], SafeChunkEngine.list_all_projects())
        assert dict(zip(entry["project_ids"], entry["project_names"])) == \
            {p: w.expect[p]["name"] for p in (P1, P2, P3)}
        history_tab._do_rerun(hist[0], manager=w.manager, parent_widget=home)
        assert len(made) == 2
        assert {p: c["all_data"]["bridge_data"]["bridge_name"] for p, c in made[1]["caches"].items()} \
            == {p: w.expect[p]["bridge_name"] for p in (P1, P2, P3)}
        w.check_all()
    finally:
        START.pop(dup, None)


def test_looking_at_projects_writes_nothing(world):
    """Home's list, project info, the comparison reads and History only read."""
    w = world
    w.open(P1)  # one open project: its lock and WAL are there too
    w.window(P1).controller.engine.force_sync()
    pump(1.5, lambda: False)  # the open's own saves are done
    before = snapshot(w.base)
    for _ in range(2):
        SafeChunkEngine.list_all_projects()
        for pid in START:
            path = w.base / pid
            SafeChunkEngine.project_status(path)
            SafeChunkEngine.get_project_info(pid)
            for name in crd.PROJECT_CHUNKS + ("comparison_cache",):
                SafeChunkEngine.read_closed_chunk(path, name)
            crd.input_fingerprint(path)
            comparison_page._read_cache_from_disk(w.base, pid)
        for win in w.manager.windows:
            win.home_widget.refresh_project_list()
        history = history_tab._ComparisonHistoryTab(manager=w.manager)
        history._render()
        history.deleteLater()
    assert snapshot(w.base) == before


def test_two_duplicates_given_the_same_id_each_get_recorded(world, monkeypatch):
    """When the ID Duplicate asks for is taken, SafeChunkEngine.new gives the
    copy a folder of its own (<id>_1); Duplicate must then open and record
    that copy, not the first one. The clash is forced: IDs are random."""
    monkeypatch.setattr(home_page, "_new_project_id", lambda: "proj_same")
    w = world
    home = w.manager.windows[0].home_widget
    home._duplicate_project(P3, "Gamma Bridge")
    home._duplicate_project(P3, "Gamma Bridge")
    copies = sorted(p["project_id"] for p in SafeChunkEngine.list_all_projects()
                    if p["display_name"] == "Gamma Bridge - Copy")
    assert len(copies) == 2
    recent = {r["project_id"]: r["open_count"] for r in sm.get_recent()}
    assert {pid: recent.get(pid) for pid in copies} == {pid: 1 for pid in copies}


def test_a_history_entry_never_points_at_a_later_project_with_a_reused_id(world, monkeypatch):
    """History keeps project IDs only. An imported project's ID is made from
    its name ("<name> (imported)"); delete it and import another project of
    the same name, and the new one gets the same ID. The old History entry
    (and recent list) then shows and re-runs the new project's data under the
    old comparison."""
    w = world
    home = w.manager.windows[0].home_widget
    archives = w.base.parent / "archives"
    archives.mkdir()

    def export(pid, dest):
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                            staticmethod(lambda *a, **k: (str(dest), "")))
        monkeypatch.setattr(export_file_mod, "show_saved", lambda *a, **k: None)
        home._share_project(pid, pid)
        assert dest.exists()

    def import_(src):
        monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName",
                            staticmethod(lambda *a, **k: (str(src), "")))
        before = {p["project_id"] for p in SafeChunkEngine.list_all_projects()}
        home._load_shared_project()
        (new,) = {p["project_id"] for p in SafeChunkEngine.list_all_projects()} - before
        return new

    export(P1, archives / "p1.3ps")
    first = import_(archives / "p1.3ps")
    sm.add_comparison([first, P2], 0)
    home._delete_pid(first, "Alpha Bridge (imported)")
    assert not (w.base / first).exists()
    # another project of the same name: P3 renamed "Alpha Bridge"
    eng, _ = SafeChunkEngine.open(P3)
    eng.rename("Alpha Bridge")
    eng.detach()
    export(P3, archives / "p3.3ps")
    second = import_(archives / "p3.3ps")
    second_bridge = SafeChunkEngine.read_closed_chunk(w.base / second, "bridge_data")["data"]
    assert second_bridge["bridge_name"] == "stress_p3 bridge"
    # the old entry was about P1's import, which is gone: it must not resolve
    # to the project imported later
    assert second != first, "the deleted project's ID was given to another project"


def test_a_closing_project_fault_is_not_shown_as_another_projects(world, monkeypatch):
    """P1 and P2 are open; P1 is closed and its final save fails (SCE-E304).
    P1's window is gone, so the snackbar shows on P2's: it must name P1, so
    it is not read as P2's, and P2's own SCE-E304 later must still show."""
    w = world
    w.open(P1)
    win2 = w.open(P2)
    shown = []
    monkeypatch.setattr(error_handler.Snackbar, "show_message",
                        classmethod(lambda cls, parent, text, *a, **k: shown.append((parent, text))))
    monkeypatch.setattr(error_handler, "_shown", set())
    monkeypatch.setattr(error_handler, "_bridge", SimpleNamespace(
        raised=SimpleNamespace(emit=lambda n, text, parent: error_handler._show(n, text, parent))))
    monkeypatch.setattr(QtWidgets.QApplication, "activeWindow", staticmethod(lambda: win2))
    engine = w.window(P1).controller.engine

    def failing_sync():
        engine._handle_error(FaultCode.SAVE_FAILED, chunks=["bridge_data"])
        return False
    monkeypatch.setattr(engine, "force_sync", failing_sync)
    w.close(P1)
    faults = [text for _, text in shown if FaultCode.SAVE_FAILED.value in text]
    assert faults and all(START[P1]["name"] in text for text in faults), "P1's fault not named as P1's"
    # P2's own fault, same chunk: shown too, not taken as already shown
    shown.clear()
    win2.controller.engine._handle_error(FaultCode.SAVE_FAILED, chunks=["bridge_data"])
    assert any(FaultCode.SAVE_FAILED.value in text and START[P1]["name"] not in text
               for _, text in shown), "P2's fault not shown"
