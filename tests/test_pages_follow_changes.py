"""Pages that show data other pages change keep up with it:
- deleting a trashed item for good refreshes its Construction Works tab, whose
  rows hold item indexes (else Edit on B opened and saved C);
- restoring a trashed material puts it back on its deliveries, and Clear all
  takes the materials off them;
- Transport rebuilds on show when the materials changed while it was hidden,
  also by pages that send no chunk_updated (Material Emissions, Excel import),
  and showing it saves nothing;
- a confirmed unit conversion holds only while the units and factor it was
  checked with stay, whichever page changes them (Construction Works,
  Transport's kg per unit, End-of-life's Edit);
- the trash warning names Carbon Emissions and End-of-life only when the
  material counts there;
- Transport's saves tell the other pages (chunk_updated)."""
import copy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget

from three_ps_lcca_gui.gui.components.carbon_emission.widgets.transport_emissions import TransportEmissions
from three_ps_lcca_gui.gui.components.structure.main import StructureTabView
from three_ps_lcca_gui.gui.components.end_of_life.main import EndOfLife
from three_ps_lcca_gui.gui.components.structure.widgets import manager
from three_ps_lcca_gui.gui.components.utils.carbon_status import (
    REASON_SUSPICIOUS, carbon_reason, conversion_key, is_conversion_confirmed,
)
from three_ps_lcca_gui.gui.components.utils.display_format import fmt_comma
from fake_project import SignalController, StoreEngine


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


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


def test_showing_transport_saves_nothing(qapp):
    """A delivery's link to a trashed or deleted material is shown, not cleaned up on show."""
    eng = StoreEngine({
        "str_foundation": {"Pile": [item("A", True)]},
        "transport_data": {"vehicles": [{
            "id": "v1", "materials": [{"uuid": "A"}, {"uuid": "X"}], "state": {},
            "vehicle": {"name": "Truck", "capacity": 1, "gross_weight": 2, "emission_factor": 1},
            "route": {"distance_km": 1}}]},
    })
    staged = []
    eng.stage_update = lambda data, chunk_name: staged.append(chunk_name)
    page = TransportEmissions(controller=SignalController(eng))
    try:
        page.show()
        qapp.processEvents()
        assert staged == []
    finally:
        page.deleteLater()


def carbon_item(name, cf_answer, confirmed=True, unit="t", den="m3"):
    """Emission factor per den, carbon cf saved as given; confirmed: the user
    confirmed this conversion on Material Emissions."""
    i = item(name, False)
    i["values"].update({"unit": unit, "carbon_emissions": {"value": 100, "unit": den, "src": ""},
                        "cf": {unit: cf_answer}})
    i["state"].update({"included_in_carbon_emission": True,
                       "carbon_conversion_confirmed": conversion_key(i["values"]) if confirmed else None})
    return i


class FakeDialog:
    """MaterialDialog stand-in: OK, returning the given get_values()."""
    values = None

    def __init__(self, *a, **k):
        pass

    def exec(self):
        return True

    def get_values(self):
        return copy.deepcopy(self.values)


@pytest.mark.parametrize("change,confirmed", [
    ({}, True),                                    # nothing that the check used changed
    ({"quantity": 5}, True),
    ({"cf": {"t": {"m3": 1, "m2": 3}}}, True),     # only an End-of-life answer added
    ({"cf": {"t": {"m3": 5}}}, False),             # factor
    ({"unit": "kg"}, False),                       # material unit
    ({"carbon_emissions": {"value": 100, "unit": "m2", "src": ""}}, False),  # carbon unit
])
def test_construction_works_edit_keeps_only_a_matching_confirmation(qapp, monkeypatch, change, confirmed):
    eng = StoreEngine({"str_foundation": {"Pile": [carbon_item("Rebar", {"m3": 1})]},
                       "str_component_registry": copy.deepcopy(REGISTRY)})
    view = StructureTabView(controller=SignalController(eng))
    new_values = copy.deepcopy(eng.store["str_foundation"]["Pile"][0]["values"])
    new_values.update(change)
    monkeypatch.setattr(FakeDialog, "values", {"values": new_values, "meta": {},
                                               "state": {"included_in_carbon_emission": True}})
    monkeypatch.setattr(manager, "MaterialDialog", FakeDialog)
    try:
        view.foundation_tab.open_edit_dialog("Pile", 0)
        qapp.processEvents()
        assert is_conversion_confirmed(eng.store["str_foundation"]["Pile"][0]) is confirmed
    finally:
        view.deleteLater()


def concrete_store():
    """Concrete in m3, emission factor per kg, 2400 kg in 1 m3, confirmed."""
    return StoreEngine({"str_foundation": {"Pile": [carbon_item("A", {"kg": 2400}, unit="m3", den="kg")]},
                        "transport_data": {"vehicles": []}})


def test_transport_kg_change_drops_the_confirmation(qapp):
    """Transport saves its kg per unit into the shared cf: a 1 there is
    no longer what was confirmed, so it shows as Suspicious Data again."""
    eng = concrete_store()
    assert carbon_reason(eng.store["str_foundation"]["Pile"][0]) == ""
    page = TransportEmissions(controller=SignalController(eng))
    try:
        page._write_back_kg({"A": 1})
        assert carbon_reason(eng.store["str_foundation"]["Pile"][0]) == REASON_SUSPICIOUS
    finally:
        page.deleteLater()


def test_end_of_life_cf_change_drops_the_confirmation(qapp, monkeypatch):
    eng = concrete_store()
    values = copy.deepcopy(eng.store["str_foundation"]["Pile"][0]["values"])
    values["cf"] = {"m3": {"kg": 1}}
    monkeypatch.setattr(FakeDialog, "values", {"values": values, "state": {"included_in_end_of_life": False}})
    monkeypatch.setattr("three_ps_lcca_gui.gui.components.end_of_life.main.MaterialDialog", FakeDialog)
    page = EndOfLife(controller=SignalController(eng))
    try:
        page._open_end_of_life_edit("str_foundation", "Pile", 0)
        assert carbon_reason(eng.store["str_foundation"]["Pile"][0]) == REASON_SUSPICIOUS
    finally:
        page.deleteLater()


def test_end_of_life_rebuilds_only_when_its_data_changed(qapp, monkeypatch):
    eng = concrete_store()
    ctl = SignalController(eng)
    page = EndOfLife(controller=ctl)
    try:
        page.show()
        qapp.processEvents()
        built = []
        original = page.on_refresh
        monkeypatch.setattr(page, "on_refresh", lambda: (built.append(1), original()))
        ctl.chunk_updated.emit("str_foundation")  # a save that changed nothing it shows
        qapp.processEvents()
        assert built == []
        data = copy.deepcopy(eng.store["str_foundation"])
        data["Pile"][0]["values"]["quantity"] = 99
        ctl.save_chunk_data("str_foundation", data)
        qapp.processEvents()
        assert built == [1]
    finally:
        page.deleteLater()


def test_transport_delete_tells_the_other_pages(qapp, monkeypatch):
    eng = StoreEngine({"str_foundation": {"Pile": []},
                       "transport_data": {"vehicles": [{"id": "v1", "materials": [], "state": {},
                                                        "vehicle": {"name": "Truck"}, "route": {}}]}})
    ctl = SignalController(eng)
    sent = []
    ctl.chunk_updated.connect(sent.append)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    page = TransportEmissions(controller=ctl)
    try:
        page._trash_vehicle("v1")
        assert sent == ["transport_data"]
        assert eng.store["transport_data"]["vehicles"][0]["state"]["in_trash"] is True
    finally:
        page.deleteLater()


@pytest.mark.parametrize("confirmed,named", [(True, True), (False, False)])
def test_trash_warning_names_carbon_only_when_counted(qapp, monkeypatch, confirmed, named):
    """An unconfirmed suspicious material is still ticked but adds nothing."""
    eng = StoreEngine({"str_foundation": {"Pile": [carbon_item("Rebar", {"m3": 1}, confirmed)]},
                       "str_component_registry": copy.deepcopy(REGISTRY)})
    view = StructureTabView(controller=SignalController(eng))
    shown = []
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda parent, title, text, *a: shown.append(text) or QMessageBox.Yes)
    try:
        view.foundation_tab.toggle_trash_status("Pile", 0, True)
        qapp.processEvents()
        assert any("Carbon Emissions" in t for t in shown) is named
    finally:
        view.deleteLater()


EOL_COMPLETE = {"reuse": {"percentage": 50, "rate": 100, "unit": "t"},
                "scrap": {"percentage": 50, "rate": 10, "unit": "t"},
                "dumping": {"rate": 5, "unit": "t"}}


@pytest.mark.parametrize("eol,named", [(EOL_COMPLETE, True), (None, False)])
def test_trash_warning_names_end_of_life_only_when_counted(qapp, monkeypatch, eol, named):
    """Ticked for End-of-life but incomplete: End-of-life leaves it out, so the warning does too."""
    i = item("Steel", False, qty=10)
    i["values"].update({"unit": "t", "end_of_life": eol})
    i["state"]["included_in_end_of_life"] = True
    eng = StoreEngine({"str_foundation": {"Pile": [i]}, "str_component_registry": copy.deepcopy(REGISTRY)})
    view = StructureTabView(controller=SignalController(eng))
    shown = []
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda parent, title, text, *a: shown.append(text) or QMessageBox.Yes)
    try:
        view.foundation_tab.toggle_trash_status("Pile", 0, True)
        qapp.processEvents()
        assert any("End-of-life" in t for t in shown) is named
    finally:
        view.deleteLater()
