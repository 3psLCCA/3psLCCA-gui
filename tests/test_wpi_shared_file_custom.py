"""A .3ps file someone shares can say anything about its WPI profiles.

A profile counts as official only when its id is an official id and its data
hashes the same as that official profile in the shipped wpi_db.json. The
file's own is_custom flag and stored hash are not trusted. Everything else
from the file is listed as custom (shown with a star, editable).
"""
import copy
import json
import os
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import three_ps_lcca_gui.gui.components.carbon_emission.widgets.traffic_emissions  # noqa: F401  (import-order quirk)
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine
from three_ps_lcca_gui.gui.components.home_page import HomePage
from three_ps_lcca_gui.gui.components.traffic_data import main as tm
from three_ps_lcca_gui.gui.components.traffic_data import wpi_selector as ws
from three_ps_lcca_gui.gui.components.utils.wpi_hash import (
    compute_hash, numbers_hash, verify_hash)
from three_ps_lcca_gui.gui.components.utils.wpi_manager import WPIManager

APP = QApplication.instance() or QApplication([])
_KEEP = []

OFFICIAL_IDS = [f"wpi_{y}" for y in range(2019, 2026)]


def official_entry(pid="wpi_2019"):
    with open(tm._WPI_DB_PATH, encoding="utf-8") as f:
        db = json.load(f)
    return copy.deepcopy(next(e for e in db["entries"] if e["metadata"]["id"] == pid))


def entry(pid="wpi_2019", is_custom=False, data=None, name=None, hash_="keep",
          drop=()):
    """A profile as it would sit in a .3ps file's custom_profiles."""
    e = official_entry("wpi_2019")
    e["metadata"]["id"] = pid
    if name is not None:
        e["metadata"]["name"] = name
    if is_custom is not None:
        e["metadata"]["is_custom"] = is_custom
    else:
        del e["metadata"]["is_custom"]
    if data is not None:
        e["data"] = data
    if hash_ == "recompute":
        e["metadata"]["hash"] = compute_hash(e["data"])
    elif hash_ != "keep":
        e["metadata"]["hash"] = hash_
    for k in drop:
        e["metadata"].pop(k, None)
    return e


def changed(data=None):
    d = copy.deepcopy(data or official_entry()["data"])
    d["small_cars"]["petrol"] = round(d["small_cars"]["petrol"] + 0.5, 4)
    return d


@pytest.fixture
def mgr():
    return WPIManager(tm._WPI_DB_PATH)


def loaded(mgr, *entries):
    mgr.load_custom_profiles(list(entries))
    return mgr._custom_profiles


def assert_officials_untouched(mgr):
    for pid in OFFICIAL_IDS:
        p = mgr.get_by_id(pid)
        assert p is not None and not p.is_custom
        assert p.data == official_entry(pid)["data"]


# ---------------------------------------------------------------- shipped data
def test_official_wpi_hashes_are_not_stale():
    """Not a behaviour test: a guard on the shipped wpi_db.json. If someone
    edits official values without updating the hash, the app hides that
    profile (and shared files can't be matched against it)."""
    from three_ps_lcca_gui.gui.components.utils.wpi_manager import COST_KEYS, VEHICLES
    with open(tm._WPI_DB_PATH, encoding="utf-8") as f:
        entries = json.load(f)["entries"]
    assert entries, "wpi_db.json has no entries"
    problems = []
    ids = [e["metadata"]["id"] for e in entries]
    if len(ids) != len(set(ids)):
        problems.append(f"duplicate ids: {ids}")
    for e in entries:
        m, data = e["metadata"], e["data"]
        if m.get("is_custom") is not False:
            problems.append(f"{m['id']}: is_custom must be false")
        if not verify_hash(data, m.get("hash", "")):
            problems.append(f"{m['id']}: stale hash")
        if sorted(data) != sorted(VEHICLES):
            problems.append(f"{m['id']}: vehicles {sorted(data)}")
        for v, costs in data.items():
            if sorted(costs) != sorted(COST_KEYS):
                problems.append(f"{m['id']}/{v}: cost keys differ")
            bad = [k for k, x in costs.items()
                   if isinstance(x, bool) or not isinstance(x, (int, float)) or x <= 0]
            if bad:
                problems.append(f"{m['id']}/{v}: not positive numbers: {bad}")
    if any("stale hash" in p for p in problems):
        problems.append("To refresh the hashes run: python "
                        "src/three_ps_lcca_gui/data/generate_wpi_hash.py")
    assert not problems, "\n".join(problems)
    # and every one of them is actually listed by the app
    mgr = WPIManager(tm._WPI_DB_PATH)
    assert mgr.unlisted == []
    assert [p.id for p in mgr.all_listed()] == ids


def test_hash_tools_agree_with_the_app():
    """generate_wpi_hash.py and devtools/wpi_tool.py each have their own copy
    of the hash function; a hash they write must pass the app's check."""
    import importlib.util
    root = Path(__file__).resolve().parent.parent

    def load(path, name):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    gen = load(Path(tm._WPI_DB_PATH).parent / "generate_wpi_hash.py", "_gen_wpi_hash")
    tool = load(root / "devtools" / "wpi_tool.py", "_wpi_tool")
    with open(tm._WPI_DB_PATH, encoding="utf-8") as f:
        entries = json.load(f)["entries"]
    odd = {"small_cars": {"petrol": 1.25, "note": "Café – ₹"}, "b": {"x": 2}}
    for data in [e["data"] for e in entries] + [odd, {}]:
        assert verify_hash(data, gen.compute_hash(data))
        assert verify_hash(data, tool._compute_hash(data))


# ---------------------------------------------------------------- the rule
def test_flag_false_exact_official_copy_is_not_listed_twice(mgr):
    assert loaded(mgr, entry()) == []
    assert [p.id for p in mgr.all_listed()] == OFFICIAL_IDS
    assert_officials_untouched(mgr)


def test_flag_false_changed_data_old_hash_becomes_custom(mgr):
    [p] = loaded(mgr, entry(data=changed()))
    assert p.is_custom
    assert p.id not in OFFICIAL_IDS
    assert_officials_untouched(mgr)


def test_flag_false_changed_data_forged_hash_becomes_custom(mgr):
    # the file's hash matches its own data, so only the official hash catches it
    [p] = loaded(mgr, entry(data=changed(), hash_="recompute"))
    assert p.is_custom
    assert_officials_untouched(mgr)


def test_flag_false_no_hash_in_file_still_checked(mgr):
    assert loaded(mgr, entry(drop=("hash",))) == []          # exact copy
    [p] = loaded(mgr, entry(data=changed(), drop=("hash",)))
    assert p.is_custom


def test_flag_false_other_years_data_under_2019_id_becomes_custom(mgr):
    [p] = loaded(mgr, entry(data=official_entry("wpi_2020")["data"]))
    assert p.is_custom
    assert mgr.get_by_id("wpi_2019").data == official_entry("wpi_2019")["data"]


def test_flag_false_unknown_id_becomes_custom(mgr):
    [p] = loaded(mgr, entry(pid="wpi_2031", name="2031"))
    assert p.is_custom and p.id == "wpi_2031"


def test_flag_false_official_data_under_unknown_id_is_custom(mgr):
    # same numbers, but not an official profile: list it as custom
    [p] = loaded(mgr, entry(pid="my_copy"))
    assert p.is_custom and p.id == "my_copy"


@pytest.mark.parametrize("flag", [None, 0, "false", "False", "", []])
def test_flag_missing_or_not_a_real_false_is_custom(mgr, flag):
    e = entry(pid="their_profile", data=changed())
    if flag is None:
        del e["metadata"]["is_custom"]
    else:
        e["metadata"]["is_custom"] = flag
    [p] = loaded(mgr, e)
    assert p.is_custom is True


def test_flag_false_keys_in_other_order_still_official(mgr):
    data = official_entry()["data"]
    shuffled = {v: dict(reversed(list(data[v].items())))
                for v in reversed(list(data))}
    assert loaded(mgr, entry(data=shuffled)) == []


def test_flag_false_one_tiny_change_becomes_custom(mgr):
    d = official_entry()["data"]
    d["hcv"]["vot_cost"] = d["hcv"]["vot_cost"] + 1e-9
    [p] = loaded(mgr, entry(data=d))
    assert p.is_custom


def test_flag_false_extra_key_becomes_custom(mgr):
    d = official_entry()["data"]
    d["small_cars"]["extra"] = 1.0
    [p] = loaded(mgr, entry(data=d))
    assert p.is_custom


# ---------------------------------------------------------------- id clashes
def test_flag_true_with_official_id_and_changed_data_gets_new_id(mgr):
    [p] = loaded(mgr, entry(is_custom=True, data=changed()))
    assert p.is_custom and p.id.startswith("wpi_custom_")
    assert mgr.get_by_id(p.id) is p
    assert_officials_untouched(mgr)


def test_flag_true_with_official_id_and_same_data_is_skipped(mgr):
    assert loaded(mgr, entry(is_custom=True)) == []


def test_normal_custom_profile_is_kept_as_is(mgr):
    e = entry(pid="wpi_custom_ab12cd34", is_custom=True, data=changed(),
              name="My 2019", hash_="recompute")
    [p] = loaded(mgr, e)
    assert (p.id, p.name, p.is_custom) == ("wpi_custom_ab12cd34", "My 2019", True)
    assert p.data == e["data"]


def test_ids_are_unique_after_loading(mgr):
    loaded(mgr, entry(data=changed()), entry(is_custom=True, data=changed(changed())),
           entry(pid="wpi_2020", data=changed()))
    ids = [p.id for p in mgr.all_listed()]
    assert len(ids) == len(set(ids))
    assert_officials_untouched(mgr)


# ---------------------------------------------------------------- names
def test_profile_passed_off_as_official_is_named_detected_as_custom(mgr):
    [p] = loaded(mgr, entry(data=changed()))
    assert p.name == "2019 (detected as custom)"


def test_unknown_id_not_marked_custom_is_named_detected_as_custom(mgr):
    [p] = loaded(mgr, entry(pid="wpi_2031", name="2031"))
    assert p.name == "2031 (detected as custom)"


def test_profile_marked_custom_keeps_its_name(mgr):
    [p] = loaded(mgr, entry(is_custom=True, data=changed(), name="My numbers"))
    assert p.name == "My numbers"


def test_two_detected_profiles_with_one_name_get_numbered(mgr):
    a, b = loaded(mgr, entry(data=changed()), entry(data=changed(changed())))
    assert (a.name, b.name) == ("2019 (detected as custom)",
                                "2019 (detected as custom) 2")


# ---------------------------------------------------------------- bad entries
@pytest.mark.parametrize("bad", [
    {},
    {"data": {}},
    {"metadata": {"id": "x", "name": "x"}},
    {"metadata": {"name": "no id"}, "data": {}},
    {"metadata": {"id": "x", "name": "x"}, "data": "not a dict"},
    {"metadata": {"id": "x", "name": "x"}, "data": None},
    {"metadata": "not a dict", "data": {}},
    "not a dict",
    None,
    42,
])
def test_unreadable_entry_is_skipped_others_load(mgr, bad):
    good = entry(pid="wpi_custom_good", is_custom=True, data=changed())
    got = loaded(mgr, bad, good)
    assert [p.id for p in got] == ["wpi_custom_good"]


@pytest.mark.parametrize("raw", [None, {}, "text", 5])
def test_custom_profiles_not_a_list_loads_nothing(mgr, raw):
    assert loaded(mgr, raw) == []
    assert [p.id for p in mgr.all_listed()] == OFFICIAL_IDS


def test_loading_twice_replaces_not_appends(mgr):
    loaded(mgr, entry(data=changed()))
    assert len(loaded(mgr, entry(data=changed()))) == 1


# ---------------------------------------------------------------- saving back
def test_saved_back_with_true_flag_and_matching_hash(mgr):
    loaded(mgr, entry(data=changed(), hash_="sha256:forged"))
    [d] = mgr.dump_custom_profiles()
    assert d["metadata"]["is_custom"] is True
    assert d["metadata"]["id"] not in OFFICIAL_IDS
    assert d["metadata"]["hash"] == compute_hash(d["data"])


# ---------------------------------------------------------------- saved table numbers
def as_floats(data):
    return {v: {k: float(x) for k, x in row.items()} for v, row in data.items()}


def test_numbers_hash_treats_whole_numbers_and_floats_alike():
    assert numbers_hash({"a": {"b": 135}}) == numbers_hash({"a": {"b": 135.0}})
    assert numbers_hash({"a": {"b": 135}}) != numbers_hash({"a": {"b": 135.5}})
    assert compute_hash({"a": 135}) != compute_hash({"a": 135.0})   # why it is needed


@pytest.mark.parametrize("pid", OFFICIAL_IDS)
def test_official_numbers_read_back_from_the_table_are_official(mgr, pid):
    """The WPI table returns floats; 2021 and 2024 store whole numbers."""
    page = tm.TrafficData()
    _KEEP.append(page)
    page._wpi_table.load_from_data(official_entry(pid)["data"])
    assert mgr.resolve_snapshot(pid, page._wpi_table.collect_to_data()) is None
    assert [p.id for p in mgr.all_listed()] == OFFICIAL_IDS


def test_changed_numbers_under_official_id_become_detected_custom(mgr):
    data = changed()
    p = mgr.resolve_snapshot("wpi_2019", data, "2019")
    assert p.is_custom and p.id not in OFFICIAL_IDS
    assert p.name == "2019 (detected as custom)"
    assert p.data == data and p.data is not data
    assert verify_hash(p.data, p.hash)
    assert mgr.get_by_id(p.id) is p
    assert_officials_untouched(mgr)


def test_name_falls_back_to_the_official_name(mgr):
    assert mgr.resolve_snapshot("wpi_2020", changed(), None).name == \
        "2020 (detected as custom)"


def test_other_years_numbers_under_2019_id_become_custom(mgr):
    p = mgr.resolve_snapshot("wpi_2019", official_entry("wpi_2020")["data"], "2019")
    assert p is not None and p.is_custom


def test_custom_profile_with_same_numbers_is_reused(mgr):
    [listed] = loaded(mgr, entry(data=changed()))
    assert mgr.resolve_snapshot("wpi_2019", as_floats(changed()), "2019") is listed
    assert len(mgr.all_listed()) == len(OFFICIAL_IDS) + 1


@pytest.mark.parametrize("selected_id", [None, "", "wpi_custom_x", "wpi_2031"])
def test_non_official_selection_is_left_alone(mgr, selected_id):
    assert mgr.resolve_snapshot(selected_id, changed(), "x") is None
    assert [p.id for p in mgr.all_listed()] == OFFICIAL_IDS


@pytest.mark.parametrize("data", [None, "text", 5, []])
def test_unreadable_numbers_are_left_alone(mgr, data):
    assert mgr.resolve_snapshot("wpi_2019", data, "2019") is None


# ---------------------------------------------------------------- dropdown
def combo_items(sel):
    c = sel._combo
    return [(c.itemText(i), c.itemData(i),
             bool(c.itemData(i, Qt.FontRole) and c.itemData(i, Qt.FontRole).bold()))
            for i in range(c.count())]


def test_dropdown_marks_forged_profile_custom(mgr):
    loaded(mgr, entry(data=changed()))                 # named "2019", flag false
    sel = ws._WPISelector(mgr)
    _KEEP.append(sel)
    items = combo_items(sel)
    officials = [t for t, _, bold in items if bold]
    assert officials == [str(y) for y in range(2019, 2026)]
    assert [t for t, _, bold in items if not bold] == ["★ 2019 (detected as custom)"]
    forged_id = next(d for t, d, _ in items if t == "★ 2019 (detected as custom)")
    sel.select_by_id(forged_id)
    assert sel.current_is_custom()
    assert sel._act_edit.isEnabled() and sel._act_delete.isEnabled()
    sel.select_by_id("wpi_2019")
    assert not sel.current_is_custom()
    assert not sel._act_edit.isEnabled() and not sel._act_delete.isEnabled()


# ---------------------------------------------------------------- real .3ps
@pytest.fixture
def projects(tmp_path, monkeypatch):
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    monkeypatch.setattr(QMessageBox, "warning",
                        staticmethod(lambda *a, **k: pytest.fail(f"warning: {a[1:]}")))
    return base


def make_shared_3ps(base, out, custom_profiles, selected_id=None, snapshot=None,
                    name=None):
    """Build a .3ps the way the app exports one: a project with a Traffic
    chunk, then an export checkpoint copied out. The app always saves
    data_snapshot; without *snapshot* the table holds official 2019."""
    base_data = official_entry()["data"]
    wpi = {"selected_profile_id": selected_id, "custom_profiles": custom_profiles,
           "data_snapshot": {"base": base_data,
                             "selected": base_data if snapshot is None else snapshot,
                             "ratio": {}}}
    if name is not None:
        wpi["selected_profile_name"] = name
    eng, status = SafeChunkEngine.new(project_id="sender", display_name="Sender",
                                      base_dir=str(base / "sender_side"))
    assert status == "SUCCESS"
    eng.stage_update({"wpi": wpi}, tm.CHUNK)
    eng.force_sync()
    name = eng.create_checkpoint(label="export", include_blobs=True)
    shutil.copy2(str(eng.checkpoint_manual / name), out)
    eng.detach()
    return out


def import_with_app(base, path, monkeypatch):
    """Run the app's own Home > Load Project code on *path*."""
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(path), "")))
    fake_home = MagicMock()
    HomePage._load_shared_project(fake_home)
    fake_home.manager.refresh_all_home_screens.assert_called_once()
    [pid] = [p for p in os.listdir(base) if p != "sender_side"]
    eng, status = SafeChunkEngine.open(pid, base_dir=str(base))
    assert status == "SUCCESS"
    chunk = eng.read_chunk(tm.CHUNK)["data"]
    eng.detach()
    return chunk


def open_traffic_page(chunk):
    page = tm.TrafficData()
    _KEEP.append(page)
    page.load_data(chunk)
    return page


def test_real_3ps_file_with_forged_official_profile(tmp_path, projects, monkeypatch):
    real_custom = entry(pid="wpi_custom_11112222", is_custom=True,
                        name="Site survey 2024", data=changed(changed()),
                        hash_="recompute")
    forged = entry(name="2019", data=changed(), hash_="recompute")   # says official
    exact = entry()                                                  # true copy
    path = make_shared_3ps(projects, tmp_path / "shared.3ps",
                           [real_custom, forged, exact])

    chunk = import_with_app(projects, path, monkeypatch)
    # the file really does claim the forged profile is official
    claims = {e["metadata"]["name"]: e["metadata"]["is_custom"]
              for e in chunk["wpi"]["custom_profiles"]}
    assert claims == {"Site survey 2024": True, "2019": False}

    page = open_traffic_page(chunk)
    items = combo_items(page._wpi_selector)
    assert [t for t, _, bold in items if bold] == [str(y) for y in range(2019, 2026)]
    assert [t for t, _, bold in items if not bold] == ["★ Site survey 2024", "★ 2019 (detected as custom)"]
    ids = [d for _, d, _ in items]
    assert len(ids) == len(set(ids))
    mgr = page._wpi_manager
    assert mgr.get_by_id("wpi_2019").data == official_entry()["data"]
    forged_id = next(d for t, d, _ in items if t == "★ 2019 (detected as custom)")
    assert mgr.get_by_id(forged_id).data == forged["data"]


def test_real_3ps_file_with_untouched_official_copy(tmp_path, projects, monkeypatch):
    path = make_shared_3ps(projects, tmp_path / "plain.3ps", [entry()],
                           selected_id="wpi_2019")
    page = open_traffic_page(import_with_app(projects, path, monkeypatch))
    items = combo_items(page._wpi_selector)
    assert [t for t, _, _ in items] == [str(y) for y in range(2019, 2026)]
    assert all(bold for _, _, bold in items)
    assert not page._wpi_selector.current_is_custom()


def test_real_3ps_file_with_changed_numbers_under_official_2019(tmp_path, projects,
                                                                 monkeypatch):
    """The file selects official 2019 but its saved table holds other numbers."""
    path = make_shared_3ps(projects, tmp_path / "numbers.3ps", [],
                           selected_id="wpi_2019", snapshot=changed(), name="2019")
    chunk = import_with_app(projects, path, monkeypatch)
    page = tm.TrafficData()
    _KEEP.append(page)
    page.controller = MagicMock(engine=None)
    page.load_data(chunk)

    sel = page._wpi_selector
    assert sel._combo.currentText() == "★ 2019 (detected as custom)"
    assert sel.current_is_custom()
    assert page._wpi_table.collect_to_data() == as_floats(changed())
    assert page._wpi_manager.get_by_id("wpi_2019").data == official_entry()["data"]

    # saved at once, so outputs read the custom profile and its own ratio
    page.controller.save_chunk_data.assert_called_once()
    name, saved = page.controller.save_chunk_data.call_args.args
    assert name == tm.CHUNK
    wpi = saved["wpi"]
    assert wpi["selected_profile_id"] == sel.current_profile().id
    assert wpi["selected_profile_name"] == "2019 (detected as custom)"
    assert wpi["profile_type"] == "custom"
    assert [e["metadata"]["id"] for e in wpi["custom_profiles"]] == [wpi["selected_profile_id"]]
    base = official_entry()["data"]
    assert wpi["data_snapshot"]["ratio"]["small_cars"]["petrol"] == pytest.approx(
        changed()["small_cars"]["petrol"] / base["small_cars"]["petrol"])


@pytest.mark.parametrize("pid", OFFICIAL_IDS)
def test_real_3ps_file_with_official_numbers_stays_official(tmp_path, projects,
                                                            monkeypatch, pid):
    path = make_shared_3ps(projects, tmp_path / "honest.3ps", [], selected_id=pid,
                           snapshot=as_floats(official_entry(pid)["data"]))
    page = tm.TrafficData()
    _KEEP.append(page)
    page.controller = MagicMock(engine=None)
    page.load_data(import_with_app(projects, path, monkeypatch))
    assert page._wpi_selector.current_profile().id == pid
    assert [p.id for p in page._wpi_manager.all_listed()] == OFFICIAL_IDS
    page.controller.save_chunk_data.assert_not_called()
