"""Pages that show data other pages change keep up with it:
- deleting a trashed item for good refreshes its Construction Works tab, whose
  rows hold item indexes (else Edit on B opened and saved C);
- restoring a trashed material puts it back on its deliveries, and Clear all
  takes the materials off them;
- Transport rebuilds on show when the materials changed while it was hidden,
  also by pages that send no chunk_updated (Material Emissions, Excel import)."""
import copy
import json

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.transport_emissions import TransportEmissions
from three_ps_lcca_gui.gui.components.structure.main import StructureTabView
from three_ps_lcca_gui.gui.components.utils.display_format import fmt_comma
from fake_project import FakeController


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class StoreEngine:
    """An open project kept in a dict."""
    def __init__(self, store):
        self.store = store

    def is_active(self):
        return True

    def read_chunk(self, chunk_name):
        return {"status": ChunkStatus.OK, "data": copy.deepcopy(self.store.get(chunk_name, {}))}

    def stage_update(self, data, chunk_name):
        self.store[chunk_name] = json.loads(json.dumps(data))


class SignalController(QObject, FakeController):
    chunk_updated = Signal(str)
    material_trashed = Signal(str)
    project_loaded = Signal()

    def __init__(self, engine):
        QObject.__init__(self)
        FakeController.__init__(self, engine)

    def save_chunk_data(self, chunk_name, data):
        self.engine.stage_update(data, chunk_name)
        self.chunk_updated.emit(chunk_name)


def item(name, trashed, qty=1, transport_snapshot=None):
    state = {"in_trash": trashed}
    if transport_snapshot is not None:
        state["_transport_snapshot"] = transport_snapshot
    return {"id": name, "values": {"material_name": name, "quantity": qty, "rate": 1, "unit": "kg"},
            "meta": {}, "state": state}


REGISTRY = {"str_foundation": {"Pile": {"is_deleted": False, "search_cat": {}}},
            "str_sub_structure": {}, "str_super_structure": {}, "str_misc": {}}


@pytest.fixture
def structure(qapp):
    """Construction Works with Pile = [A (trashed), B, C], shown."""
    eng = StoreEngine({"str_foundation": {"Pile": [item("A", True), item("B", False), item("C", False)]},
                       "str_component_registry": copy.deepcopy(REGISTRY)})
    host = QWidget()  # the window: Trash finds the view as window().findChild
    view = StructureTabView(controller=SignalController(eng))
    QVBoxLayout(host).addWidget(view)
    host.show()
    qapp.processEvents()
    yield eng, view
    host.close()
    host.deleteLater()


def tab_rows(view):
    """(material name, data index) of each row of Foundation's Pile table."""
    table = view.foundation_tab.sections["Pile"]
    return [(table.item(r, 0).text(), table.item(r, 6).data(Qt.UserRole)) for r in range(table.rowCount())]


def saved_names(eng):
    return [i["values"]["material_name"] for i in eng.store["str_foundation"]["Pile"]]


@pytest.mark.parametrize("delete", ["one", "all"])
def test_delete_for_good_refreshes_the_tab_indexes(qapp, structure, delete, monkeypatch):
    eng, view = structure
    view.toggle_trash_view()
    qapp.processEvents()
    if delete == "one":
        view.trash_view.permanent_delete("str_foundation", "Pile", 0)
    else:
        monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Yes)  # confirm
        view.trash_view._delete_all()
    qapp.processEvents()
    view.toggle_trash_view()
    qapp.processEvents()
    assert saved_names(eng) == ["B", "C"]
    # every row points at its own item
    assert [(name, saved_names(eng)[idx]) for name, idx in tab_rows(view)] == [("B", "B"), ("C", "C")]


def test_restore_puts_the_material_back_on_its_delivery(qapp):
    entry = {"uuid": "A"}
    eng = StoreEngine({
        "str_foundation": {"Pile": [item("A", True, transport_snapshot=[{"vehicle_id": "v1", "entry": entry}])]},
        "str_component_registry": copy.deepcopy(REGISTRY),
        "transport_data": {"vehicles": [{"id": "v1", "materials": []},
                                        {"id": "v2", "materials": []}]},
    })
    view = StructureTabView(controller=SignalController(eng))
    try:
        view.trash_view.toggle_trash_status("str_foundation", "Pile", 0, should_trash=False)
        qapp.processEvents()
        assert eng.store["transport_data"]["vehicles"] == [{"id": "v1", "materials": [entry]},
                                                           {"id": "v2", "materials": []}]
        assert "_transport_snapshot" not in eng.store["str_foundation"]["Pile"][0]["state"]
    finally:
        view.deleteLater()


def test_transport_rebuilds_on_show_after_a_silent_material_change(qapp):
    # vehicle: 1 t capacity, 2 t gross (1 t empty), 1 km, EF 1: 3 kgCO2e a trip
    eng = StoreEngine({
        "str_foundation": {"Pile": [item("A", False, qty=2000)]},
        "transport_data": {"vehicles": [{
            "id": "v1", "materials": [{"uuid": "A"}], "state": {},
            "vehicle": {"name": "Truck", "capacity": 1, "gross_weight": 2, "emission_factor": 1},
            "route": {"distance_km": 1}}]},
    })
    page = TransportEmissions(controller=SignalController(eng))
    try:
        page.show()
        qapp.processEvents()
        assert page.total_lbl.text() == f"{fmt_comma(6.0)} kgCO₂e"  # 2 trips
        page.hide()
        # Material Emissions / Excel import write without chunk_updated
        eng.store["str_foundation"]["Pile"][0]["values"]["quantity"] = 5000
        page.show()
        qapp.processEvents()
        assert page.total_lbl.text() == f"{fmt_comma(15.0)} kgCO₂e"  # 5 trips
    finally:
        page.deleteLater()


def test_clear_all_takes_the_materials_off_their_deliveries(qapp, monkeypatch):
    eng = StoreEngine({
        "str_foundation": {"Pile": [item("B", False), item("C", False)]},
        "str_component_registry": copy.deepcopy(REGISTRY),
        "transport_data": {"vehicles": [{"id": "v1", "materials": [{"uuid": "B"}, {"uuid": "X"}]}]},
    })
    host = QWidget()
    view = StructureTabView(controller=SignalController(eng))
    QVBoxLayout(host).addWidget(view)
    try:
        host.show()
        qapp.processEvents()
        monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Yes)  # confirm
        view.foundation_tab.delete_component("Pile")
        qapp.processEvents()
        # no dead link left on the delivery (Results would warn about it)
        assert eng.store["transport_data"]["vehicles"][0]["materials"] == [{"uuid": "X"}]
        view.trash_view.toggle_trash_status("str_foundation", "Pile", 0, should_trash=False)  # B
        qapp.processEvents()
        assert eng.store["transport_data"]["vehicles"][0]["materials"] == [{"uuid": "X"}, {"uuid": "B"}]
    finally:
        host.close()
        host.deleteLater()
