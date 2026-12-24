"""Results page validation cards and their "Fix ... →" buttons.

Tabbed pages (Construction Works Data, Carbon Emissions Data) report one card
per tab, keyed "Page — Tab"; the button opens that tab and highlights it in
the sidebar. Construction Works Data puts all Trash items in one
"Construction Works Data — Trash" card, whose button opens the Trash view.
"""
import copy

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus  # noqa: E402
from three_ps_lcca_gui.gui.project_window import ProjectWindow  # noqa: E402
from fake_project import GENERAL_INFO  # noqa: E402

CWD = "Construction Works Data"
CED = "Carbon Emissions Data"


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _item(qty, rate, trash=False):
    return {"values": {"quantity": qty, "rate": rate}, "state": {"in_trash": trash}}


CHUNKS = {
    "str_foundation": {"Piles": [_item(10, 5), _item(2, 3, trash=True), _item(1, 1, trash=True)]},
    "str_sub_structure": {"Pier": [_item(4, 4, trash=True)]},   # all trashed: cost 0
    "str_super_structure": {"Deck": [_item(3, 7)]},              # fine: no card
    "str_misc": {},                                              # empty: cost 0
}


class _Engine:
    """An open project holding CHUNKS; saves are ignored."""
    log_history = []

    @staticmethod
    def get_health_report():
        return {}

    @staticmethod
    def stage_update(data, chunk_name):
        pass

    @staticmethod
    def delete_chunk(chunk_name):  # failed checks remove the comparison cache
        return {"status": ChunkStatus.MISSING, "error": ""}

    @staticmethod
    def write_user_meta(key, value):
        return True

    @staticmethod
    def is_active():
        return True

    @staticmethod
    def read_chunk(cid):
        """A fresh dict per read, as the engine gives."""
        return {"status": "ok", "data": copy.deepcopy(GENERAL_INFO if cid == "general_info" else CHUNKS.get(cid, {}))}


class _Manager:
    windows = []

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture(scope="module")
def window(qapp):
    w = ProjectWindow(_Manager(), controller=None)
    w.controller.engine = _Engine()
    w._setup_project_ui()
    w._project_ui_ready = True
    for name in w._page_names:
        w._get_or_create_widget(name)
    yield w
    w.deleteLater()


# ── Construction Works Data: one entry per tab ──────────────────────────────

TRASH_MSG = ["3 materials in the Trash are excluded from cost calculations",
             "Foundation: 2", "Sub-Structure: 1"]


def test_construction_warnings_are_per_tab(window):
    """Cost 0 per tab, saying why; all Trash items in one entry, one line per tab."""
    tabs = window.widget_map[CWD].validate_tabs()
    assert list(tabs) == ["Sub-Structure", "Miscellaneous", "Trash"]
    assert tabs["Sub-Structure"]["warnings"] == [
        "No active materials - the 1 material is in the Trash"]
    assert tabs["Miscellaneous"]["warnings"] == ["No materials added"]
    assert tabs["Trash"]["warnings"] == TRASH_MSG
    assert all(t["errors"] == [] for t in tabs.values())


def test_all_trashed_plural_and_rate_zero(window, monkeypatch):
    monkeypatch.setitem(CHUNKS, "str_sub_structure",
                        {"Pier": [_item(4, 4, trash=True), _item(1, 2, trash=True)]})
    monkeypatch.setitem(CHUNKS, "str_misc", {"Rails": [_item(5, 0), _item(2, 0)]})
    tabs = window.widget_map[CWD].validate_tabs()
    assert tabs["Sub-Structure"]["warnings"] == [
        "No active materials - all 2 are in the Trash"]
    assert tabs["Miscellaneous"]["warnings"] == [
        "Total cost is 0 - every material has rate 0"]


def test_trash_count_singular(window, monkeypatch):
    monkeypatch.setitem(CHUNKS, "str_foundation", {"Piles": [_item(10, 5)]})
    tabs = window.widget_map[CWD].validate_tabs()
    assert tabs["Trash"]["warnings"] == [
        "1 material in the Trash is excluded from cost calculations", "Sub-Structure: 1"]


def test_no_trash_no_trash_card(window, monkeypatch):
    monkeypatch.setitem(CHUNKS, "str_foundation", {"Piles": [_item(10, 5)]})
    monkeypatch.setitem(CHUNKS, "str_sub_structure", {"Pier": [_item(4, 4)]})
    assert "Trash" not in window.widget_map[CWD].validate_tabs()


def test_construction_validate_prefixes_tab_name(window):
    res = window.widget_map[CWD].validate()
    assert res["errors"] == []
    assert res["warnings"] == [
        "Sub-Structure: No active materials - the 1 material is in the Trash",
        "Miscellaneous: No materials added",
        *[f"Trash: {m}" for m in TRASH_MSG]]


def test_construction_without_project_has_no_warnings(qapp):
    from three_ps_lcca_gui.gui.components.structure.main import StructureTabView
    assert StructureTabView(controller=None).validate_tabs() == {}


def test_results_cards_keyed_page_and_tab(window, monkeypatch):
    shown = {}
    monkeypatch.setattr(window.outputs_page, "show_results",
                        lambda errors, warnings: shown.update(errors=errors, warnings=warnings))
    window.outputs_page.register_pages(window.widget_map)
    window.outputs_page.run_validation()
    keys = list(shown["warnings"]) + list(shown["errors"])
    assert f"{CWD} — Sub-Structure" in keys
    assert f"{CWD} — Miscellaneous" in keys
    assert f"{CWD} — Trash" in keys
    assert f"{CWD} — Foundation" not in keys            # its Trash is in the Trash card
    assert f"{CWD} — Super-Structure" not in keys
    assert CWD not in keys and CED not in keys          # never a whole-page card
    assert all(" — " in k for k in keys if k.startswith((CWD, CED)))


# ── "Fix ... →" navigation ──────────────────────────────────────────────────

@pytest.mark.parametrize("page, tab", [
    (CWD, "Foundation"), (CWD, "Sub-Structure"), (CWD, "Super-Structure"),
    (CWD, "Miscellaneous"),
    (CED, "Social Cost of Carbon"), (CED, "Material Emissions"),
    (CED, "Transportation Emissions"), (CED, "Machinery/Equipment Emissions"),
    (CED, "Traffic Rerouting Emissions"),
])
def test_fix_button_opens_the_tab(window, page, tab):
    widget = window.widget_map[page]
    window.content_stack.setCurrentWidget(window.outputs_page)
    window._navigate_to_page(f"{page} — {tab}")
    assert window.content_stack.currentWidget() is widget
    assert widget.tab_view.tabText(widget.tab_view.currentIndex()) == tab
    assert window.sidebar.currentItem().text(0) == tab


def test_trash_card_opens_trash(window):
    widget = window.widget_map[CWD]
    window.content_stack.setCurrentWidget(window.outputs_page)
    window._navigate_to_page(f"{CWD} — Trash")
    assert window.content_stack.currentWidget() is widget
    assert widget.content_stack.currentIndex() == 1      # Trash view
    assert window.sidebar.currentItem().text(0) == CWD
    widget.toggle_trash_view()                           # Back
    assert widget.content_stack.currentIndex() == 0


@pytest.mark.parametrize("tab", ["Foundation", "Sub-Structure", "Super-Structure",
                                 "Miscellaneous"])
def test_tab_card_leaves_trash_view(window, tab):
    """A tab card opens the tab, even if the Trash was open."""
    widget = window.widget_map[CWD]
    widget.toggle_trash_view()                           # user had the Trash open
    assert widget.content_stack.currentIndex() == 1
    window._navigate_to_page(f"{CWD} — {tab}")
    assert widget.content_stack.currentIndex() == 0
    assert widget.tab_view.tabText(widget.tab_view.currentIndex()) == tab


@pytest.mark.parametrize("page", [
    "General Information", "Bridge Data", CWD, "Traffic Data", "Financial Data",
    CED, "Maintenance and Repair", "End-of-life", "Demolition",
])
def test_fix_button_opens_whole_page(window, page):
    """Plain page names, and cards saved before per-tab keys existed."""
    window.content_stack.setCurrentWidget(window.outputs_page)
    window._navigate_to_page(page)
    assert window.content_stack.currentWidget() is window.widget_map[page]
    assert window.sidebar.currentItem().text(0) == page
