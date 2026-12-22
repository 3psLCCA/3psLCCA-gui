"""Social Cost of Carbon page (Ricke / Custom / SCCWidget) - blind, spec-driven tests.

Expected values are read directly from the DB / built from the spec, not from the page.
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
pd = pytest.importorskip("pandas")

from three_ps_lcca_gui.gui.components.carbon_emission.widgets.scc_tabs import ricke as R  # noqa: E402
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.scc_tabs.custom import CustomWidget  # noqa: E402
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.scc_widget import SCCWidget  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.form_builder.form_builder import _PLACEHOLDER  # noqa: E402
from fake_project import EmptyProject, FakeController  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def ricke(qapp):
    w = R.RickeWidget(project_controller=FakeController(EmptyProject()))
    yield w
    w.deleteLater()


@pytest.fixture
def custom(qapp):
    w = CustomWidget(project_controller=FakeController(EmptyProject()))
    yield w
    w.deleteLater()


@pytest.fixture
def scc(qapp):
    w = SCCWidget(controller=FakeController(EmptyProject()))
    yield w
    w.deleteLater()


# ── spec constants ───────────────────────────────────────────────────────────
NA_ERR = "Selected combination has no data in the DB - change this combination."
USD0 = "USD Conversion Rate is 0 - please verify the value"
CPI0 = "CPI Ratio is 0 - please verify the value"
SCC0 = "Social Cost of Carbon is 0 - please verify the value"
SCC_HI = ("Social Cost of Carbon is above 100 per kg CO₂e - "
          "please verify the value is per kg, not per tonne")

PCT = {"16.7% (Optimistic)": "16.7%", "50.0% (Central)": "50%", "83.3% (Pessimistic)": "83.3%"}
SSP_CODE = {"SSP1 (Sustainability)": "SSP1", "SSP2 (Middle of the Road)": "SSP2",
            "SSP3 (Regional Rivalry)": "SSP3", "SSP4 (Inequality)": "SSP4",
            "SSP5 (Fossil-fueled Development)": "SSP5"}
CLOSEST = {"SSP1": "rcp60", "SSP2": "rcp60", "SSP3": "rcp85", "SSP4": "rcp60", "SSP5": "rcp85"}
DMG_CODE = {"BHM SR (Short Run)": "bhm_sr", "BHM RP SR (Rich/Poor Short Run)": "bhm_richpoor_sr",
            "BHM LR (Long Run)": "bhm_lr", "BHM RP LR (Rich/Poor Long Run)": "bhm_richpoor_lr"}

VALID = dict(
    ssp="SSP2 (Middle of the Road)",
    rcp="Closest RCP (Default)",
    dmg_func="BHM SR (Short Run)",
    dmg_params="Bootstrap (Full Uncertainty)",
    climate_uncertainty="Uncertain (Bootstrapped)",
    discounting="Growth-adjusted (prtp=2%, η=1.5)",
    percentile="50.0% (Central)",
)
NA_COMBO = dict(VALID, dmg_params="Estimates (Central Params)",
                climate_uncertainty="Expected (Central Projections)")


def _set_combo(w, key, text):
    c = w._field_map[key]
    idx = c.findText(text)
    assert idx >= 0, f"{key}: option {text!r} not found"
    c.setEnabled(True)
    c.setCurrentIndex(idx)


def fill(w, iso3="WLD", cpi=1.0, usd=1.0, **over):
    vals = dict(VALID, **over)
    _set_combo(w, "iso3", iso3)
    for k, v in vals.items():
        _set_combo(w, k, v)
    w._field_map["cpi_ratio"].setValue(cpi)
    w._field_map["usd_to_local_rate"].setValue(usd)
    w._print_ricke_cost()


def db_row(iso3, ssp_label, dmg_label, par, cli, disc_label, rcp=None):
    ssp = SSP_CODE[ssp_label]
    d = R._DISC_MAP[disc_label]
    key = (iso3, DMG_CODE[dmg_label], par, cli, ssp, rcp or CLOSEST[ssp], d["prtp"], d["eta"], d["dr"])
    return R._get_db().loc[key]


def fmt(x):
    return f"{x:,.2f}"


def has(lst, msg):
    return any(msg in str(m) for m in lst)


# ── _lookup on NA data ───────────────────────────────────────────────────────
@pytest.mark.parametrize("ssp", list(SSP_CODE))
@pytest.mark.parametrize("dmg", list(DMG_CODE))
def test_lookup_na_combo_returns_na_without_exception(ssp, dmg):
    df = R._get_db()
    s = SSP_CODE[ssp]
    vals, reason = R._lookup(df, "WLD", DMG_CODE[dmg], "estimates", "expected", s, CLOSEST[s],
                             R._DISC_MAP[VALID["discounting"]])
    assert vals is None
    assert reason == "na"


def test_lookup_missing_key():
    vals, reason = R._lookup(R._get_db(), "ZZZ", "bhm_sr", "bootstrap", "uncertain", "SSP2",
                             "rcp60", R._DISC_MAP[VALID["discounting"]])
    assert (vals, reason) == (None, "missing")


# ── Ricke widget on NA combos ────────────────────────────────────────────────
@pytest.mark.parametrize("ssp", list(SSP_CODE))
@pytest.mark.parametrize("dmg", list(DMG_CODE))
def test_ricke_na_combo_is_missing(ricke, ssp, dmg):
    fill(ricke, **dict(NA_COMBO, ssp=ssp, dmg_func=dmg))
    assert ricke._lbl_scc.text() == "No Result"
    assert ricke._lbl_range.text() == ""
    assert ricke.get_cost() is None
    assert ricke.get_result_data("x")["cost_of_carbon_local"] == 0.0
    assert NA_ERR in ricke.validate()["errors"]


@pytest.mark.parametrize("pct", list(PCT))
def test_ricke_valid_to_na_does_not_keep_old_value(ricke, pct):
    fill(ricke, percentile=pct, usd=83.0)
    assert ricke.get_cost() is not None
    old = ricke._lbl_scc.text()
    _set_combo(ricke, "dmg_params", NA_COMBO["dmg_params"])
    _set_combo(ricke, "climate_uncertainty", NA_COMBO["climate_uncertainty"])
    assert ricke._lbl_scc.text() == "No Result"
    assert ricke._lbl_scc.text() != old
    assert ricke._lbl_range.text() == ""
    assert ricke.get_cost() is None
    assert ricke.get_result_data("x")["cost_of_carbon_local"] == 0.0


# ── Ricke valid combos: cost per kg ──────────────────────────────────────────
@pytest.mark.parametrize("iso3", ["WLD", "IND", "USA", "CHN"])
@pytest.mark.parametrize("pct", list(PCT))
@pytest.mark.parametrize("cpi,usd", [(1.0, 1.0), (1.0, 83.25), (1.27, 83.25), (0.5, 0.75), (2.0, 1000.0)])
def test_ricke_cost_matches_db(ricke, iso3, pct, cpi, usd):
    if ricke._field_map["iso3"].findText(iso3) < 0:
        pytest.skip(f"{iso3} not in DB")
    fill(ricke, iso3=iso3, percentile=pct, cpi=cpi, usd=usd)
    raw = float(db_row(iso3, VALID["ssp"], VALID["dmg_func"], "bootstrap", "uncertain",
                       VALID["discounting"])[PCT[pct]])
    exp = raw * ricke._field_map["cpi_ratio"].value() * ricke._field_map["usd_to_local_rate"].value() / 1000
    assert ricke.get_cost() == pytest.approx(exp, rel=1e-9)
    assert ricke.get_result_data("m")["cost_of_carbon_local"] == pytest.approx(exp, rel=1e-9)
    assert ricke.get_result_data("m")["unit"].endswith("/kgCO₂e")
    assert ricke._lbl_scc.text() != "No Result"
    assert not has(ricke.validate()["errors"], NA_ERR)


def test_percentiles_ordered(ricke):
    costs = []
    for pct in PCT:
        fill(ricke, percentile=pct, usd=80.0)
        costs.append(ricke.get_cost())
    assert costs[0] <= costs[1] <= costs[2]


@pytest.mark.parametrize("cpi", [1.0, 1.35])
@pytest.mark.parametrize("usd", [1.0, 83.25])
def test_ci_label_converted(ricke, cpi, usd):
    fill(ricke, cpi=cpi, usd=usd)
    row = db_row("WLD", VALID["ssp"], VALID["dmg_func"], "bootstrap", "uncertain", VALID["discounting"])
    c = ricke._field_map["cpi_ratio"].value()
    u = ricke._field_map["usd_to_local_rate"].value()
    lo, hi = float(row["16.7%"]) * c * u, float(row["83.3%"]) * c * u
    text = ricke._lbl_range.text()
    assert fmt(lo) in text
    assert fmt(hi) in text


# ── Ricke warnings / required ────────────────────────────────────────────────
def test_usd_zero_warns(ricke):
    fill(ricke, usd=0.0)
    assert has(ricke.validate()["warnings"], USD0)


def test_cpi_zero_warns(ricke):
    fill(ricke, cpi=0.0)
    assert has(ricke.validate()["warnings"], CPI0)


def test_normal_values_no_zero_warnings(ricke):
    fill(ricke, cpi=1.2, usd=83.0)
    w = ricke.validate()["warnings"]
    assert not has(w, USD0) and not has(w, CPI0)


@pytest.mark.parametrize("key", list(VALID) + ["iso3"])
def test_missing_selection_is_error(ricke, key):
    fill(ricke)
    c = ricke._field_map[key]
    c.setEnabled(True)
    idx = c.findText(_PLACEHOLDER)
    if idx < 0:
        idx = c.findText("-- select --")
    assert idx >= 0
    c.setCurrentIndex(idx)
    assert ricke.validate()["errors"]
    assert ricke.get_cost() is None
    assert ricke.get_result_data("x")["cost_of_carbon_local"] == 0.0


# ── Custom ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("val,expect", [
    (0.0, SCC0), (100.01, SCC_HI), (101.0, SCC_HI), (5000.0, SCC_HI), (1e6, SCC_HI),
    (100.0, None), (7.08, None), (0.01, None), (50.0, None),
])
def test_custom_warnings(custom, val, expect):
    custom._field_map["scc_value"].setValue(val)
    w = custom.validate()["warnings"]
    for m in (SCC0, SCC_HI):
        assert has(w, m) == (m == expect), (val, w)


@pytest.mark.parametrize("val", [0.0, 0.01, 7.08, 100.0, 1234.56])
def test_custom_result(custom, val):
    custom._field_map["scc_value"].setValue(val)
    r = custom.get_result_data("Custom")
    assert r["cost_of_carbon_local"] == pytest.approx(val)
    assert r["unit"].endswith("/kgCO₂e")
    assert r["selected_mode"] == "Custom"


# ── SCCWidget ────────────────────────────────────────────────────────────────
RL, CL = "K. Ricke et al. (Country-Level)", "Custom / Manual Override"


def test_selector_switches(scc):
    sel = scc._field_map["selector"]
    sel.setCurrentIndex(1)
    assert scc._active() is scc._sub_b
    sel.setCurrentIndex(0)
    assert scc._active() is scc._sub_a


def test_validate_delegates(scc):
    fill(scc._sub_a, **NA_COMBO)
    scc._sub_b._field_map["scc_value"].setValue(0.0)
    scc._field_map["selector"].setCurrentIndex(0)
    v = scc.validate()
    assert NA_ERR in v["errors"] and not has(v["warnings"], SCC0)
    scc._field_map["selector"].setCurrentIndex(1)
    v = scc.validate()
    assert has(v["warnings"], SCC0) and NA_ERR not in v["errors"]


def test_result_from_active_mode(scc):
    fill(scc._sub_a, usd=83.0)
    scc._sub_b._field_map["scc_value"].setValue(7.08)
    scc._field_map["selector"].setCurrentIndex(0)
    d = scc.get_data_dict()
    assert d["source"] == RL
    assert d["result"]["cost_of_carbon_local"] == pytest.approx(scc._sub_a.get_cost())
    scc._field_map["selector"].setCurrentIndex(1)
    d = scc.get_data_dict()
    assert d["source"] == CL
    assert d["result"]["cost_of_carbon_local"] == pytest.approx(7.08)


def test_roundtrip_ricke(qapp, scc):
    fill(scc._sub_a, percentile="83.3% (Pessimistic)", cpi=1.3, usd=83.0)
    scc._field_map["selector"].setCurrentIndex(0)
    data = scc.get_data_dict()
    w2 = SCCWidget(controller=FakeController(EmptyProject()))
    try:
        w2.load_data(data)
        assert w2._field_map["selector"].currentIndex() == 0
        assert w2.get_data_dict()["result"]["cost_of_carbon_local"] == pytest.approx(
            data["result"]["cost_of_carbon_local"])
    finally:
        w2.deleteLater()


@pytest.mark.parametrize("payload", [
    {"source": CL, "custom": {"scc_value": 7.08}},
    {"source": "custom", "custom": {"entered_value": 7.08}},
    {"mode": "custom", "custom": {"entered_value": 7.08}},
])
def test_roundtrip_custom_incl_legacy(scc, payload):
    scc.load_data(payload)
    assert scc._field_map["selector"].currentIndex() == 1
    assert scc.get_data_dict()["result"]["cost_of_carbon_local"] == pytest.approx(7.08)


# ── Same unit for both modes ─────────────────────────────────────────────────
@pytest.mark.parametrize("pct", list(PCT))
@pytest.mark.parametrize("cpi,usd", [(1.0, 83.0), (1.27, 83.25), (1.0, 1.0)])
def test_custom_and_ricke_same_unit(ricke, custom, pct, cpi, usd):
    fill(ricke, percentile=pct, cpi=cpi, usd=usd)
    r = ricke.get_cost()
    custom._field_map["scc_value"].setValue(r)
    assert custom.get_cost() == pytest.approx(r, abs=0.005 + 1e-9)
    assert custom.get_result_data("c")["unit"] == ricke.get_result_data("r")["unit"]
