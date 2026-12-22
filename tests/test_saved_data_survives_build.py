"""A page built on a saved project shows the saved data and does not write
over it: Machinery saved its defaults at build, and Custom SCC saved its value
under a key it never loaded from (and Ricke's country lock saved during load)."""
import copy
import json

import pytest
from PySide6.QtWidgets import QApplication

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.machinery_emissions import MachineryEmissions
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.scc_widget import SCCWidget
from fake_project import FakeController
from test_scc_validation import CL, RL, fill


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class StoreEngine:
    """An open project kept in a dict; every save is recorded."""
    def __init__(self, store):
        self.store = store
        self.saves = []

    def is_active(self):
        return True

    def read_chunk(self, chunk_name):
        return {"status": ChunkStatus.OK, "data": copy.deepcopy(self.store.get(chunk_name, {}))}

    def stage_update(self, data, chunk_name):
        self.saves.append(chunk_name)
        self.store[chunk_name] = json.loads(json.dumps(data))


class SavingController(FakeController):
    def save_chunk_data(self, chunk_name, data):
        self.engine.stage_update(data, chunk_name)


MACHINERY = {
    "mode": "lumpsum", "default_days": 7, "detailed": {"rows": []},
    "lumpsum": {"elec_consumption_per_day": 123.0, "elec_days": 5, "elec_ef": 0.5,
                "fuel_consumption_per_day": 9.0, "fuel_days": 3},
    "remarks": "", "total_kgCO2e": 1.0,
}
CUSTOM_SCC = {"source": "Custom / Manual Override",
              "custom": {"scc_value": 77.0, "source": "", "comments": ""}}


def test_machinery_build_keeps_the_saved_data(qapp):
    eng = StoreEngine({"machinery_emissions_data": copy.deepcopy(MACHINERY),
                       "bridge_data": {"duration_construction_months": 5}})
    w = MachineryEmissions(controller=SavingController(eng))
    try:
        qapp.processEvents()  # the deferred refresh_from_engine
        assert eng.saves == []
        assert w._current_mode() == "lumpsum"
        assert w.get_data_dict()["lumpsum"]["elec_consumption_per_day"] == pytest.approx(123.0)
    finally:
        w.deleteLater()


def test_custom_scc_build_and_reload_keep_the_saved_value(qapp):
    eng = StoreEngine({"social_cost_data": copy.deepcopy(CUSTOM_SCC)})
    w = SCCWidget(controller=SavingController(eng))
    try:
        qapp.processEvents()
        assert eng.saves == []
        assert w._sub_b.get_cost() == pytest.approx(77.0)
        # a restore: the project is loaded again with another value
        eng.store["social_cost_data"]["custom"]["scc_value"] = 11.0
        w._on_project_reloaded()
        qapp.processEvents()
        assert eng.saves == []
        assert w.get_data_dict()["result"]["cost_of_carbon_local"] == pytest.approx(11.0)
    finally:
        w.deleteLater()


def test_custom_scc_edit_saves_under_the_key_it_loads(qapp):
    eng = StoreEngine({"social_cost_data": copy.deepcopy(CUSTOM_SCC)})
    w = SCCWidget(controller=SavingController(eng))
    try:
        qapp.processEvents()
        w._sub_b._field_map["scc_value"].setValue(42.0)
        assert eng.store["social_cost_data"]["custom"]["scc_value"] == pytest.approx(42.0)
    finally:
        w.deleteLater()


def scc_results_read(w) -> float:
    """The SCC as data_preparer.prepare_input reads it: the Carbon Emissions
    page's data, social_cost_data, result, cost_of_carbon_local."""
    carbon = {w.get_data()["chunk"]: w.get_data()["data"]}
    return carbon["social_cost_data"]["result"]["cost_of_carbon_local"]


@pytest.mark.parametrize("mode", [RL, CL])
def test_results_get_the_entered_scc_after_reopen(qapp, mode):
    eng = StoreEngine({})
    w = SCCWidget(controller=SavingController(eng))
    qapp.processEvents()
    w._field_map["selector"].setCurrentIndex([RL, CL].index(mode))
    if mode == RL:
        fill(w._sub_a, iso3="IND", cpi=1.2, usd=83.0)  # the project's country: locked on reopen
    else:
        w._sub_b._field_map["scc_value"].setValue(77.0)
    entered = scc_results_read(w)
    assert entered > 0
    w.deleteLater()

    reopened = SCCWidget(controller=SavingController(eng))  # built on the saved chunk
    try:
        qapp.processEvents()
        assert scc_results_read(reopened) == pytest.approx(entered)
    finally:
        reopened.deleteLater()
