"""Hypothesis stateful check of every allow/reject decision on the way to a
comparison, through the real app (offscreen, temporary projects only).

Three projects start as New Project makes them, each then calculated once
(ok), so every run begins able to compare. Hypothesis runs random
sequences of what a user (or another program) can do:

  calculate   open the project in a real window and press Calculate; the
              checks pass and core succeeds, the checks pass and core fails,
              or the checks fail (make_project's inputs are incomplete).
              Opening an analysed project calculates again on its own.
  edit        change one input chunk while the project is closed
  resave      save a chunk again with the same values
  damage      every copy of one input chunk becomes unreadable (lost)
  compare     Home's Compare or History's re-run on all three projects

The test keeps its own model: the inputs each project had when its last
calculation succeeded (none after a failed one). After every compare:

  a project is compared  <=>  its last calculation succeeded and its inputs
                              are the same now and none is lost
  the snackbar names exactly the projects left out (none: no snackbar)
  no window opens with fewer than two; comparing writes nothing
"""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("hypothesis")

from hypothesis import HealthCheck, event, settings, strategies as st  # noqa: E402
from hypothesis.stateful import (  # noqa: E402
    RuleBasedStateMachine, initialize, precondition, rule,
)

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus, SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui.components.outputs import comparison_page  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.common_requested_data import PROJECT_CHUNKS  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402
import test_compare_fresh_results as fresh  # noqa: E402
from test_compare_fresh_results import FakeWindow, history_rerun, home_compare  # noqa: E402
from test_reopen_analysed import fake_calculation  # noqa: E402
from test_two_windows_own_project import make_project, pump  # noqa: E402

PIDS = ["proj_a", "proj_b", "proj_c"]
NAMES = ["Bridge A", "Bridge B", "Bridge C"]
# input chunks a hand edit may change: not the structure chunks, whose pages
# expect {component: [items]} and would not open on a random value
EDITABLE = [c for c in PROJECT_CHUNKS if not c.startswith("str_")]

values = st.none() | st.booleans() | st.integers(-1000, 1000) \
    | st.floats(allow_nan=False, allow_infinity=False, width=32) | st.text(max_size=6)


def inputs(pid, base):
    """The project's inputs as saved now: {chunk: data}, None for a lost chunk."""
    out = {}
    for name in PROJECT_CHUNKS:
        read = SafeChunkEngine.read_closed_chunk(Path(base) / pid, name)
        out[name] = None if read["status"] is ChunkStatus.LOST else read["data"]
    return out


def save(pid, chunk, data):
    eng, status = SafeChunkEngine.open(pid)
    assert status == "SUCCESS"
    eng.stage_update(data, chunk)
    eng.force_sync()
    eng.detach()


def snapshot(base):
    return {p: p.read_bytes() for p in Path(base).rglob("*") if p.is_file()}


class CompareFlow(RuleBasedStateMachine):

    @initialize()
    def setup(self):
        self.mp = pytest.MonkeyPatch()
        self.tmp = tempfile.mkdtemp()
        self.base = os.path.join(self.tmp, "projects")
        os.mkdir(self.base)
        self.mp.chdir(self.tmp)
        self.mp.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: self.base))
        self.snacks = []
        self.mp.setattr(comparison_page.Snackbar, "show_message",
                        classmethod(lambda cls, parent, text, **kw:
                                    self.snacks.append((text, kw))))
        self.mp.setattr(comparison_page, "ComparisonResultWindow", FakeWindow)
        self.mp.setattr(comparison_page._sm, "add_comparison", lambda *a, **k: 1)
        self.mp.setattr(fresh, "PIDS", PIDS)
        self.mp.setattr(fresh, "NAMES", NAMES)
        for pid, name in zip(PIDS, NAMES):
            make_project(pid, "INR", "metric", name)
        self.calculated = {pid: None for pid in PIDS}  # inputs at the last good run
        self.lost = set()
        self.parent = QtWidgets.QWidget()
        self.windows = {}
        # every run starts with all three analysed, so windows open and are replaced;
        # the random steps then edit, damage and calculate them again
        for pid in PIDS:
            assert self.run_calculate(pid, "ok") == "done"

    def teardown(self):
        self.mp.undo()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── user actions ────────────────────────────────────────────────────────

    def run_calculate(self, pid, outcome):
        """Open the project in a real window, press Calculate, close it; the model
        keeps its inputs as saved once closed when the run succeeded."""
        step = pytest.MonkeyPatch()
        try:
            if outcome != "checks_fail":
                fake_calculation(step, fail=outcome == "core_fails")
            manager = ProjectManager()
            manager.open_project(pid)
            assert pump(60, lambda: any(w.has_project_loaded() and "Demolition" in w.widget_map
                                        for w in manager.windows))
            win = next(w for w in manager.windows if w.has_project_loaded())
            page = win.outputs_page
            # an analysed project calculates again as it opens: let that finish
            assert pump(30, lambda: page._current_status != "calculating"
                        and not win._needs_initial_landing)
            page._current_status = "idle"
            win._run_calculate()  # the user presses Calculate
            assert pump(30, lambda: page._current_status in ("issues", "calc_error", "done"))
            path = Path(win.controller.engine.project_path)
            win.close()
            assert pump(30, lambda: not (path / ".lock").exists())
            for w in list(manager.windows):
                w.deleteLater()
            QtWidgets.QApplication.processEvents()
        finally:
            step.undo()
        self.calculated[pid] = inputs(pid, self.base) if outcome == "ok" else None
        return page._current_status

    @precondition(lambda self: len(self.lost) < len(PIDS))
    # "ok" twice as likely, so compares with two or more fresh projects happen
    @rule(data=st.data(), outcome=st.sampled_from(["ok", "ok", "core_fails", "checks_fail"]))
    def calculate(self, data, outcome):
        pid = data.draw(st.sampled_from([p for p in PIDS if p not in self.lost]), label="pid")
        status = self.run_calculate(pid, outcome)
        event(f"calculate: {outcome} -> {status}")

    @precondition(lambda self: len(self.lost) < len(PIDS))
    @rule(data=st.data(), chunk=st.sampled_from(EDITABLE), value=values)
    def edit(self, data, chunk, value):
        pid = data.draw(st.sampled_from([p for p in PIDS if p not in self.lost]), label="pid")
        current = SafeChunkEngine.read_closed_chunk(Path(self.base) / pid, chunk)["data"]
        save(pid, chunk, {**current, "hypothesis_note": value})

    @precondition(lambda self: len(self.lost) < len(PIDS))
    @rule(data=st.data(), chunk=st.sampled_from(PROJECT_CHUNKS))
    def resave(self, data, chunk):
        pid = data.draw(st.sampled_from([p for p in PIDS if p not in self.lost]), label="pid")
        read = SafeChunkEngine.read_closed_chunk(Path(self.base) / pid, chunk)
        if read["status"] is ChunkStatus.OK:  # a missing chunk stays missing
            save(pid, chunk, read["data"])

    @precondition(lambda self: len(self.lost) < len(PIDS))
    @rule(data=st.data(), chunk=st.sampled_from(EDITABLE))
    def damage(self, data, chunk):
        pid = data.draw(st.sampled_from([p for p in PIDS if p not in self.lost]), label="pid")
        copies = list((Path(self.base) / pid).rglob(f"{chunk}.lcca*"))
        if not copies:
            return  # never saved: nothing to damage
        for f in copies:
            f.write_bytes(b"not a chunk")
        self.lost.add(pid)  # opening it would ask Start empty: not opened again

    @rule(compare=st.sampled_from([home_compare, history_rerun]))
    def compare(self, compare):
        self.snacks.clear()
        before = snapshot(self.base)
        old = dict(self.windows)
        compare(self.windows, self.parent)

        now = {pid: inputs(pid, self.base) for pid in PIDS}
        fresh_pids = [p for p in PIDS
                      if self.calculated[p] is not None
                      and self.calculated[p] == now[p]
                      and None not in now[p].values()]
        left_out = [NAMES[PIDS.index(p)] for p in PIDS if p not in fresh_pids]

        new = {k: w for k, w in self.windows.items() if old.get(k) is not w}
        if len(fresh_pids) >= 2:
            assert list(new) == [frozenset(fresh_pids)], (fresh_pids, list(new))
            assert new[frozenset(fresh_pids)].pids == fresh_pids
            assert new[frozenset(fresh_pids)].names == [NAMES[PIDS.index(p)] for p in fresh_pids]
            if frozenset(fresh_pids) in old:
                assert old[frozenset(fresh_pids)].closed  # never the older window
        else:
            assert new == {}
        if left_out:
            assert len(self.snacks) == 1, self.snacks
            text, kw = self.snacks[0]
            assert kw == {"timeout_ms": 0, "kind": "error"}
            assert all(n in text for n in left_out), (left_out, text)
            assert not any(NAMES[PIDS.index(p)] in text for p in fresh_pids), text
            assert ("at least two" in text) == (len(fresh_pids) < 2), text
        else:
            assert self.snacks == []
        assert snapshot(self.base) == before  # comparing writes nothing
        # --hypothesis-show-statistics: shows the sequences reached every case
        event(f"compare: {len(fresh_pids)} fresh, {len(left_out)} left out")
        event(f"compare: old window replaced: {frozenset(fresh_pids) in old and len(fresh_pids) >= 2}")


CompareFlow.TestCase.settings = settings(
    max_examples=30, stateful_step_count=12, deadline=None,
    suppress_health_check=list(HealthCheck))
test_compare_flow = CompareFlow.TestCase
