"""Each project window reads its own project, never the last window created.

Two windows are open: A on a metric INR project, then B on an imperial USD
project. A's pages must still show INR, A's material dialog must list metric
units, and editing a material in A must change only A's project.
common_requested_data kept one global controller, set each time a window was
created, so A's pages read B's project and a material edit in A saved B's
Construction Works data into A. The unit dropdowns were one global list too,
set to the unit system of the last window that loaded.
Reports: A's report built again after B opened had B's data, and every
project's agency logo went to one shared temp file, so A's cover could show
B's logo.
"""
import base64
import copy
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from pylatex.utils import escape_latex  # noqa: E402

from three_ps_lcca_gui.code_to_latex import boq_latex  # noqa: E402
from three_ps_lcca_gui.code_to_latex.pdf_generation_v3 import lcca_report_builder as rb  # noqa: E402
from three_ps_lcca_gui.code_to_latex.pdf_generation_v3.sections.title_page import title_page  # noqa: E402
from three_ps_lcca_gui.core.safechunk_engine import FaultCode, SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui import project_manager  # noqa: E402
from three_ps_lcca_gui.gui.components import home_page  # noqa: E402
from three_ps_lcca_gui.gui.project_manager import ProjectManager  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets import manager as structure_manager  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets.defaults import STRUCTURE_DEFAULTS  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets.material_dialog import MaterialDialog  # noqa: E402
from three_ps_lcca_gui.gui.components.utils import common_requested_data as crd  # noqa: E402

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


def logo(pid):
    """A base64 'PNG' (the signature is all the cover checks), different per project."""
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + pid.encode()).decode()


DISCOUNT = {"proj_inr": 6.7, "proj_usd": 3.1}  # other tests' projects get 5.0


def make_project(pid, currency, unit_system, name=None):
    """A project as the New Project dialog makes it. Foundation has a Piles
    component (both projects) and one named after the project; the bridge
    name, discount rate and agency logo differ per project."""
    eng, status = SafeChunkEngine.new(pid, display_name=name or pid)
    assert status == "SUCCESS"
    eng.stage_update({"project_country": "India",
                      "project_currency": currency, "unit_system": unit_system,
                      "agency_logo": logo(pid)}, "general_info")
    eng.stage_update({"project_country": "India", "bridge_name": f"{pid} bridge"}, "bridge_data")
    eng.stage_update({"discount_rate": DISCOUNT.get(pid, 5.0)}, "financial_data")
    eng.stage_update(copy.deepcopy(STRUCTURE_DEFAULTS), "str_component_registry")
    eng.stage_update({"Piles": [material(f"{pid} pile")],
                      f"ONLY_IN_{pid}": [material(f"{pid} only")]}, "str_foundation")
    eng.force_sync()
    eng.detach()


@pytest.fixture
def open_window(tmp_path, monkeypatch):
    """Opens a window on proj_inr or proj_usd; both are made, none is open."""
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

    open_window.manager = manager
    yield open_window
    for win in list(manager.windows):
        win.controller.close_project()
        win.close()
        win.deleteLater()
    APP.processEvents()


@pytest.fixture
def two_windows(open_window):
    return open_window("proj_inr"), open_window("proj_usd")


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
        saved = win.controller.get_chunk("str_foundation")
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


def test_helpers_read_their_own_project(two_windows):
    """Every read goes through common_requested_data with the window's own
    controller; each helper must return that project's values."""
    for win, currency, units in zip(two_windows, ("INR", "USD"), ("metric", "imperial")):
        ctrl, pid = win.controller, win.project_id
        assert crd.get_project_name(ctrl) == pid
        assert crd.get_currency(ctrl) == currency
        assert crd.get_unit_system(ctrl) == units
        assert crd.get_general_info(ctrl)["agency_logo"] == logo(pid)
        assert crd.get_bridge_data(ctrl)["bridge_name"] == f"{pid} bridge"
        assert crd.get_financial_data(ctrl)["discount_rate"] == DISCOUNT[pid]
        assert set(crd.get_chunk(ctrl, "str_foundation")) == {"Piles", f"ONLY_IN_{pid}"}
        assert crd.get_all_data(ctrl)["bridge_data"]["bridge_name"] == f"{pid} bridge"


def test_report_built_again_after_another_project_opens_is_unchanged(open_window):
    """Open A, build A's report, open B, build A's report again: the same
    document, with nothing of B's."""
    def report(win):
        return rb.build_structured_code_to_latex_report_document(win.controller)

    win_a = open_window("proj_inr")
    first = report(win_a)
    win_b = open_window("proj_usd")
    report_b = report(win_b)
    again = report(win_a)
    assert again == first
    for tex, own, other in ((again, "proj_inr", "proj_usd"), (report_b, "proj_usd", "proj_inr")):
        assert escape_latex(f"{own} bridge") in tex
        assert escape_latex(other) not in tex
    # B's currency never in A's report (B's report says INR in the WPI caption,
    # which is always INR, so it is not checked the other way)
    assert "USD" not in again


def test_each_report_build_uses_its_own_agency_logo(two_windows, tmp_path, monkeypatch):
    """Build A's PDF, then B's, then A's again (pdflatex faked): each build
    runs in a folder of its own, never the shared temp folder itself, and finds
    its own project's logo there."""
    builds = []   # (build folder, logo bytes) per pdflatex run

    def fake_pdflatex(cmd, cwd=None, **kwargs):
        tex = (Path(cwd) / cmd[-1]).read_text(encoding="utf-8")
        assert "{agency_logo.png}" in tex
        builds.append((Path(cwd).resolve(), (Path(cwd) / "agency_logo.png").read_bytes()))
        (Path(cwd) / cmd[-1]).with_suffix(".pdf").write_bytes(b"%PDF")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(rb, "_require_pdflatex", lambda: None)
    monkeypatch.setattr(rb.subprocess, "run", fake_pdflatex)
    win_a, win_b = two_windows
    folders = set()
    for win in (win_a, win_b, win_a):
        builds.clear()
        boq_latex.build_boq_pdf(win.controller, str(tmp_path / f"{win.project_id}.pdf"))
        assert builds and {logo_bytes for _, logo_bytes in builds} == {base64.b64decode(logo(win.project_id))}
        folder = {cwd for cwd, _ in builds}
        assert len(folder) == 1 and Path(tempfile.gettempdir()).resolve() not in folder
        folders |= folder
    assert len(folders) == 3
