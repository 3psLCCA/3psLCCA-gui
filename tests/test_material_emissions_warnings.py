"""Material Emissions tab: validate() warnings, and the unit check behind
'Suspicious Data' (mass material with a non-mass emission factor)."""
import copy
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.gui.components.carbon_emission.widgets.material_emissions import (  # noqa: E402
    MaterialEmissions,
)
from three_ps_lcca_gui.gui.components.utils.unit_resolver import (  # noqa: E402
    analyze_conversion_sympy,
    answer_for_cf,
)
from fake_project import FakeController  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class _Engine:
    def __init__(self, data):
        self.data = data

    def read_chunk(self, name):
        return {"status": "ok", "data": self.data.get(name, {})}

    def stage_update(self, **_):
        pass


def _Ctl(data):
    return FakeController(_Engine(data))


def it(name, q=10, unit="m3", ef=100, den="m3", cf=None, inc=True, conf=False):
    """cf: carbon's factor (den per 1 material unit), saved the way the
    dialog saves it - as values.cf in the SI unit of den's kind."""
    ans = answer_for_cf(unit, den, cf) if cf is not None else None
    return {
        "values": {"material_name": name, "quantity": q, "unit": unit,
                   "carbon_emissions": {"value": ef, "unit": den, "src": ""},
                   "cf": {unit: {ans[0]: ans[1]}} if ans and ans[1] is not None else None},
        "state": {"included_in_carbon_emission": inc, "carbon_conversion_confirmed": conf},
        "meta": {},
    }


def run(qapp, *items):
    page = MaterialEmissions(controller=_Ctl(copy.deepcopy({"str_foundation": {"Pile": list(items)}})))
    res = page.validate()
    page.deleteLater()
    assert res["errors"] == []
    return res["warnings"]


def test_no_materials(qapp):
    page = MaterialEmissions(controller=_Ctl({}))
    assert page.validate()["warnings"] == [
        "No materials are available for emission calculations - "
        "add material entries in the Construction Works Data section first"
    ]


def test_all_fine(qapp):
    assert run(qapp, it("Concrete"), it("Steel", unit="t", den="t")) == []


def test_all_user_excluded(qapp):
    assert run(qapp, it("Concrete", inc=False), it("Steel", inc=False)) == [
        "All 2 materials are excluded from the calculation, so material emission is 0 kgCO₂e - please verify"
    ]


def test_some_user_excluded_is_silent(qapp):
    assert run(qapp, it("Concrete"), it("Steel", inc=False)) == []


@pytest.mark.parametrize("ef", [None, "", 0, "abc"])
def test_missing_emission_factor(qapp, ef):
    assert run(qapp, it("Concrete"), it("Sand", ef=ef)) == [
        "Emission factor is missing or 0 for Sand - it is excluded from the calculation; set it with the Edit button"
    ]


def test_missing_ef_many_names_shortened(qapp):
    w = run(qapp, *[it(n, ef=None) for n in "ABCDE"])
    assert w == ["Emission factor is missing or 0 for A, B, C and 2 more - "
                 "these are excluded from the calculation; set it with the Edit button"]


@pytest.mark.parametrize("cf", [None, 0, -2])
def test_conversion_factor_missing(qapp, cf):
    """t vs m3 needs a factor; none, 0 or negative is not saved - missing."""
    assert run(qapp, it("Rebar", unit="t", den="m3", cf=cf)) == [
        "Conversion factor is missing for Rebar - it is excluded from the calculation; set it with the Edit button"
    ]


def test_same_kind_needs_no_factor(qapp):
    """t vs kg converts by itself - nothing saved, nothing missing."""
    assert run(qapp, it("Steel", unit="t", den="kg")) == []


def test_missing_carbon_unit(qapp):
    assert run(qapp, it("Concrete", den="")) == [
        "Carbon unit is missing for Concrete - it is excluded from the calculation; set it with the Edit button"
    ]


def test_mass_material_volume_factor_cf_1(qapp):
    assert run(qapp, it("Concrete"), it("Rebar", unit="t", den="m3", cf=1)) == [
        "Conversion factor does not match the material unit and the emission factor unit for Rebar - "
        "it is excluded from the calculation until it is checked with the Edit button"
    ]


def test_mass_material_volume_factor_confirmed(qapp):
    assert run(qapp, it("Rebar", unit="t", den="m3", cf=1, conf=True)) == []


def test_mass_material_volume_factor_real_cf(qapp):
    assert run(qapp, it("Rebar", unit="t", den="m3", cf=0.127)) == []


@pytest.mark.parametrize("q", [0, "abc"])
def test_included_adds_zero(qapp, q):
    assert run(qapp, it("Concrete", q=q)) == [
        "Concrete adds 0 kgCO₂e - quantity is 0 or not a number; "
        "please verify it in the Construction Works Data section"
    ]


def test_negative_emission_factor(qapp):
    assert run(qapp, it("Timber", ef=-500)) == [
        "Emission factor is negative for Timber - please verify the value",
        "Total material emission is negative (-5,000.00 kgCO₂e) - please verify the values",
    ]


def test_negative_quantity(qapp):
    assert run(qapp, it("Concrete", q=-10)) == [
        "Quantity is negative for Concrete - please verify it in the Construction Works Data section",
        "Total material emission is negative (-1,000.00 kgCO₂e) - please verify the values",
    ]


def test_negative_item_positive_total_no_total_warning(qapp):
    w = run(qapp, it("Concrete", ef=1000), it("Timber", ef=-1))
    assert w == ["Emission factor is negative for Timber - please verify the value"]


def test_mixed(qapp):
    w = run(qapp, it("Concrete"), it("Sand", ef=None),
            it("Rebar", unit="t", den="m3", cf=1), it("Brick", inc=False))
    assert len(w) == 2
    assert w[0].startswith("Emission factor is missing or 0 for Sand")
    assert w[1].startswith("Conversion factor does not match") and "Rebar" in w[1]


def test_validate_repeatable(qapp):
    page = MaterialEmissions(controller=_Ctl({"str_foundation": {"Pile": [it("Sand", ef=None)]}}))
    first = page.validate()
    assert all(page.validate() == first for _ in range(3))


# --- unit check -------------------------------------------------------------

@pytest.mark.parametrize("mat,den,cf,suspicious", [
    ("t", "m3", 1, True),       # mass vs volume, CF 1 = placeholder
    ("kg", "m2", 1, True),      # mass vs area
    ("t", "m3", 0.4, False),    # real CF given
    ("t", "t", 1, False),       # same unit
    ("t", "kg", 1000, False),   # same dimension, right CF
    ("t", "kg", 1, True),       # same dimension, wrong CF
    ("m3", "t", 1, True),       # volume vs mass (Case 4, unchanged)
    ("m3", "m3", 1, False),
])
def test_unit_check(mat, den, cf, suspicious):
    assert analyze_conversion_sympy(mat, den, cf)["is_suspicious"] is suspicious

