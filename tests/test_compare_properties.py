"""Property checks (Hypothesis) for Compare and the input fingerprint.

Compare: for any group of 2-4 analysed projects and any of them with changed
inputs, from Home or History, the window holds exactly the fresh projects (none
opens with fewer than two), the snackbar names exactly the ones left out,
nothing on disk changes, and comparing again closes the window before.

Fingerprint: the same saved data gives the same fingerprint whatever its key
order; any change to a value in any input chunk gives another one.
"""
import json
import tempfile
from pathlib import Path

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
hypothesis = pytest.importorskip("hypothesis")

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui.components.outputs import comparison_page  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.common_requested_data import (  # noqa: E402
    PROJECT_CHUNKS, input_fingerprint,
)
from test_compare_fresh_results import (  # noqa: E402
    FakeWindow, analyse, edit_inputs, history_rerun, home_compare,
)
from test_two_windows_own_project import make_project  # noqa: E402
import test_compare_fresh_results as fresh  # noqa: E402

SLOW = settings(max_examples=25, deadline=None,
                suppress_health_check=[HealthCheck.function_scoped_fixture])


@pytest.fixture
def env(monkeypatch):
    """Points the app at a new temporary folder for each example; fakes the
    snackbar, the comparison window and the app's comparison history."""
    holder = {}
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: holder["base"]))
    snacks = []
    monkeypatch.setattr(comparison_page.Snackbar, "show_message",
                        classmethod(lambda cls, parent, text, **kw: snacks.append((text, kw))))
    monkeypatch.setattr(comparison_page, "ComparisonResultWindow", FakeWindow)
    monkeypatch.setattr(comparison_page._sm, "add_comparison", lambda *a, **k: 1)
    return holder, snacks, QtWidgets.QWidget()


def snapshot(base):
    return {p: p.read_bytes() for p in Path(base).rglob("*") if p.is_file()}


@SLOW
@given(n=st.integers(2, 4), data=st.data(),
       compare=st.sampled_from([home_compare, history_rerun]))
def test_compare_keeps_exactly_the_fresh_projects(env, monkeypatch, n, data, compare):
    holder, snacks, parent = env
    pids = [f"proj_{i}" for i in range(n)]
    names = [f"Bridge {i}" for i in range(n)]
    stale = data.draw(st.sets(st.sampled_from(pids)), label="stale")
    monkeypatch.setattr(fresh, "PIDS", pids)
    monkeypatch.setattr(fresh, "NAMES", names)
    snacks.clear()
    with tempfile.TemporaryDirectory() as tmp:
        holder["base"] = tmp
        for pid, name in zip(pids, names):
            make_project(pid, "INR", "metric", name)
            analyse(pid, {pid: 1})
        for pid in stale:
            edit_inputs(pid)
        before = snapshot(tmp)

        windows = {}
        compare(windows, parent)

        fresh_pids = [p for p in pids if p not in stale]
        left_out = [names[pids.index(p)] for p in pids if p in stale]
        if len(fresh_pids) >= 2:
            assert list(windows) == [frozenset(fresh_pids)]
            win = windows[frozenset(fresh_pids)]
            assert win.pids == fresh_pids and win.shown
        else:
            assert windows == {}
        if left_out:
            assert len(snacks) == 1
            text, kw = snacks[0]
            assert kw == {"timeout_ms": 0, "kind": "error"}
            assert all(name in text for name in left_out)
            assert not any(names[pids.index(p)] in text for p in fresh_pids)
        else:
            assert snacks == []
        assert snapshot(tmp) == before  # Compare writes nothing

        if windows:  # comparing again builds a new window and closes the old one
            old = windows[frozenset(fresh_pids)]
            compare(windows, parent)
            assert old.closed and windows[frozenset(fresh_pids)] is not old


json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-10**9, 10**9)
    | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=8),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=5), inner, max_size=3),
    max_leaves=8,
)
chunk_data = st.dictionaries(st.text(min_size=1, max_size=6), json_values, min_size=1, max_size=5)


def save(pid, chunk, data):
    eng, status = SafeChunkEngine.open(pid)
    assert status == "SUCCESS"
    eng.stage_update(data, chunk)
    eng.force_sync()
    eng.detach()


@SLOW
@given(chunk=st.sampled_from(PROJECT_CHUNKS), data=chunk_data, other=st.data())
def test_fingerprint_follows_the_data_not_its_key_order(env, chunk, data, other):
    holder, snacks, parent = env
    with tempfile.TemporaryDirectory() as tmp:
        holder["base"] = tmp
        make_project("proj_x", "INR", "metric")
        path = Path(tmp) / "proj_x"
        save("proj_x", chunk, data)
        first = input_fingerprint(path)
        assert first is not None
        assert input_fingerprint(path) == first  # reading again: the same

        reordered = dict(reversed(list(data.items())))
        save("proj_x", chunk, reordered)
        assert input_fingerprint(path) == first  # key order does not matter

        key = other.draw(st.sampled_from(sorted(data)), label="key")
        new_value = other.draw(json_values.filter(
            lambda v: json.dumps(v, sort_keys=True) != json.dumps(data[key], sort_keys=True)),
            label="new value")
        save("proj_x", chunk, {**data, key: new_value})
        assert input_fingerprint(path) != first  # any change to a value is seen
