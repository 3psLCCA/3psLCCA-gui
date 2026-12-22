"""Each project window reads its own project, never the last window created.

Two windows are open: A on a metric INR project, then B on an imperial USD
project. A's pages must still show INR, A's material dialog must list metric
units, and editing a material in A must change only A's project.
common_requested_data kept one global controller, set each time a window was
created, so A's pages read B's project and a material edit in A saved B's
Construction Works data into A. The unit dropdowns were one global list too,
set to the unit system of the last window that loaded.
"""
import copy
import time

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import Qt  # noqa: E402

from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets import manager as structure_manager  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets.defaults import STRUCTURE_DEFAULTS  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets.material_dialog import MaterialDialog  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
MAINTENANCE = "Maintenance and Repair"
CONSTRUCTION = "Construction Works Data"


def pump(seconds, until):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        APP.processEvents()
        if until():
            return True
        time.sleep(0.02)
    return until()


def material(name):
    return {"values": {"material_name": name, "quantity": 1.0, "rate": 1.0, "unit": "cum"},
            "meta": {"source": "manual"}, "state": {"in_trash": False}}


def make_project(pid, currency, unit_system):
    """A project as the New Project dialog makes it. Foundation has a Piles
    component (both projects) and one named after the project."""
    eng, status = SafeChunkEngine.new(pid, display_name=pid)
    assert status == "SUCCESS"
    eng.stage_update({"project_name": pid, "project_country": "India",
                      "project_currency": currency, "unit_system": unit_system}, "general_info")
    eng.stage_update({"project_country": "India"}, "bridge_data")
    eng.stage_update(copy.deepcopy(STRUCTURE_DEFAULTS), "str_component_registry")
    eng.stage_update({"Piles": [material(f"{pid} pile")],
                      f"ONLY_IN_{pid}": [material(f"{pid} only")]}, "str_foundation")
    eng.force_sync()
    eng.detach()


@pytest.fixture
def two_windows(tmp_path, monkeypatch):
    base = tmp_path / "projects"
    base.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SafeChunkEngine, "get_default_base_dir",
                        staticmethod(lambda *a, **k: str(base)))
    make_project("proj_inr", "INR", "metric")
    make_project("proj_usd", "USD", "imperial")
    manager = ProjectManager()

    def open_window(pid):
        manager.open_project(pid)
        assert pump(60, lambda: any(w.project_id == pid and w.has_project_loaded()
                                    for w in manager.windows))
        return next(w for w in manager.windows if w.project_id == pid)

    win_a = open_window("proj_inr")
    win_b = open_window("proj_usd")
    yield win_a, win_b
    for win in list(manager.windows):
        win.controller.close_project()
        win.close()
        win.deleteLater()
    APP.processEvents()


def maintenance_suffix(win):
    page = win._get_or_create_widget(MAINTENANCE)
    page._sync_currency_suffix()
    return page.bearing_rate.suffix()


def test_first_window_keeps_its_own_currency(two_windows):
    win_a, win_b = two_windows
    assert "USD" in maintenance_suffix(win_b)
    assert "INR" in maintenance_suffix(win_a)


class _EditDialog:
    """The material dialog, with the user changing the material's name."""
    def __init__(self, *args, **kwargs):
        pass

    def exec(self):
        return True

    def get_values(self):
        return {"values": {"material_name": "edited in A", "quantity": 1.0, "rate": 1.0,
                           "unit": "cum"}, "meta": {}, "state": {}}


def test_editing_a_material_changes_only_its_own_project(two_windows, monkeypatch):
    win_a, win_b = two_windows
    monkeypatch.setattr(structure_manager, "MaterialDialog", _EditDialog)
    page = win_a._get_or_create_widget(CONSTRUCTION)
    page.foundation_tab.open_edit_dialog("Piles", 0)
    pump(1, lambda: False)

    def names(win):
        saved = win.controller.engine.fetch_chunk("str_foundation")
        return {comp: [i["values"]["material_name"] for i in items]
                for comp, items in saved.items()}

    assert names(win_a) == {"Piles": ["edited in A"], "ONLY_IN_proj_inr": ["proj_inr only"]}
    assert names(win_b) == {"Piles": ["proj_usd pile"], "ONLY_IN_proj_usd": ["proj_usd only"]}


def dialog_units(win, monkeypatch):
    """Unit codes in the window's Add Material dialog, built as the app builds it."""
    made = []

    def record(*args, **kwargs):
        made.append(MaterialDialog(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(structure_manager, "MaterialDialog", record)
    monkeypatch.setattr(MaterialDialog, "exec", lambda self: False)
    monkeypatch.setattr(MaterialDialog, "show", lambda self: None)
    page = win._get_or_create_widget(CONSTRUCTION)
    page.foundation_tab.open_dialog("Piles")
    model = made[-1]._build_full_unit_model()
    codes = {model.item(r).data(Qt.UserRole) for r in range(model.rowCount())}
    made[-1].deleteLater()
    return codes


def test_each_window_lists_its_own_units(two_windows, monkeypatch):
    win_a, win_b = two_windows
    units_a = dialog_units(win_a, monkeypatch)
    units_b = dialog_units(win_b, monkeypatch)
    assert {"m3", "kg"} <= units_a and not {"ft3", "lb"} & units_a
    assert {"ft3", "lb"} <= units_b and not {"m3", "kg"} & units_b
