"""Blind tests for has_co2_label and the Excel import carbon-unit warning.

Written from the spec only, not from the implementation.
"""
import pytest

pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("pandas")

from three_ps_lcca_gui.gui.components.utils.unit_resolver import has_co2_label  # noqa: E402
from three_ps_lcca_gui.gui.components.structure import excel_importer as ei  # noqa: E402

ALL_KEYS = ("src_id", "name", "quantity", "unit", "rate", "rate_src",
            "carbon_emission", "carbon_emission_units_den", "conversion_factor",
            "carbon_emission_src", "reuse_pct", "reuse_rate", "scrap_pct", "scrap_rate", "dumping_rate",
            "component")
PREFIX = "Carbon unit saved as 'kgCO₂e/{}'"


def rec(**kw):
    r = {k: "" for k in ALL_KEYS}
    r.update(_row_num=2, _errors=[], _warnings=[])
    r.update(kw)
    return r


def check(den):
    r = rec(name="Pile", unit="m", quantity="100", rate="7501",
            carbon_emission="0.11", conversion_factor="1060",
            carbon_emission_units_den=den)
    return ei.verify_schema({"CAT#Foundation": [r]})["CAT#Foundation"][0]


def carbon_warnings(r, den):
    return [w for w in r["_warnings"] if str(w).startswith(PREFIX.format(den))]


# ── has_co2_label ──────────────────────────────────────────────────────


@pytest.mark.parametrize("text", [
    "kgCO₂/kg", "kgCO2e/kg", "KGCO2E", "kgco2", "kgCO₂e", "per kgCO2e",
    # any prefix, any case, ₂ or 2, with or without a space
    "tCO2e", "tCO₂e/t", "TCO2", "tco2e/kg", "gCO2/kg", "gco₂e",
    "MtCO2e", "CO2", "co₂", "CO2e/kg", "kg CO2", "kg CO₂e/kg",
])
def test_has_co2_label_true(text):
    assert has_co2_label(text) is True


@pytest.mark.parametrize("text", [
    "kg", "t/km", "m3", "cum", "tonne", "kg/m3", "",
    None, "C02", "CO", "co 2",  # zero for O, no 2, split by a space
])
def test_has_co2_label_false(text):
    assert has_co2_label(text) is False


# ── verify_schema warning ──────────────────────────────────────────────


@pytest.mark.parametrize("den", ["kgCO₂/kg", "kgCO2e/kg", "KGCO2E", "kgCO₂e",
                                 "tCO2e/kg", "tCO₂e", "gCO2/kg", "CO2"])
def test_co2_in_den_warns_not_errors(den):
    r = check(den)
    hits = carbon_warnings(r, den)
    assert len(hits) == 1, r["_warnings"]
    assert not any("Carbon unit" in str(e) for e in r["_errors"])
    assert r["_errors"] == []  # still imports


@pytest.mark.parametrize("den", ["kg", "t/km", "tonne", "m3", ""])
def test_plain_den_no_warning(den):
    r = check(den)
    assert not any("Carbon unit saved as" in str(w) for w in r["_warnings"])
    assert not any("Carbon unit saved as" in str(e) for e in r["_errors"])


@pytest.mark.parametrize("den", ["kg", "kgCO₂/kg", "tCO2e/kg"])
def test_stored_carbon_unit(den):
    """The file's unit is saved as given, in carbon_emissions.unit."""
    assert ei._record_values(check(den))["carbon_emissions"]["unit"] == den


# ── Status pill text ───────────────────────────────────────────────────


@pytest.mark.parametrize("msg, pill", [
    ("Carbon unit saved as 'kgCO₂e/tkgCO₂/kg'", "Saved as 'kgCO₂e/tkgCO₂/kg'"),
    ("Unknown unit 'xyz' - verify before importing", "Unknown unit"),  # short label kept
    ("Short message", "Short message"),
    # no short label: breaks at a word, never mid-word
    ("Something went wrong with this row today", "Something went wrong with this\nrow today"),
    # more than two lines: the second ends in "…"
    ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen",
     "one two three four five six\nseven eight nine ten eleven…"),
])
def test_pill_text(msg, pill):
    assert ei._short_issue(msg) == pill
