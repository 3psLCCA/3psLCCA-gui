"""Material Emissions tab: validate() warnings, the unit check behind
'Suspicious Data' (mass material with a non-mass emission factor), and that
the tables always show the saved data: showing only reads, Include, Exclude
and Edit save and rebuild, a change made elsewhere shows on show."""
import copy
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.gui.components.carbon_emission.widgets.material_emissions import (  # noqa: E402
    MaterialEmissions,
)
from three_ps_lcca_gui.gui.components.utils.carbon_status import (  # noqa: E402
    REASON_EXCLUDED,
    REASON_INCOMPLETE,
    REASON_SUSPICIOUS,
    carbon_reason,
    conversion_key,
)
from three_ps_lcca_gui.code_to_latex.structure_work_data_latex import collect_for_emissions  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.display_format import fmt_comma  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.unit_resolver import (  # noqa: E402
    analyze_conversion_sympy,
    answer_for_cf,
)
from fake_project import FakeController, SignalController, StoreEngine  # noqa: E402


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
    dialog saves it - as values.cf in the SI unit of den's kind.
    conf: the user confirmed this conversion on Material Emissions."""
    ans = answer_for_cf(unit, den, cf) if cf is not None else None
    values = {"material_name": name, "quantity": q, "unit": unit,
              "carbon_emissions": {"value": ef, "unit": den, "src": ""},
              "cf": {unit: {ans[0]: ans[1]}} if ans and ans[1] is not None else None}
    return {
        "values": values,
        "state": {"included_in_carbon_emission": inc,
                  "carbon_conversion_confirmed": conversion_key(values) if conf else None},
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


def test_refresh_saves_nothing(qapp):
    """Showing the page only reads: no stage_update, the chunk is unchanged,
    and a suspicious material is still shown as excluded with its reason."""
    data = {"str_foundation": {"Pile": [it("Concrete"), it("Rebar", unit="t", den="m3", cf=1),
                                        it("Sand", ef=None), it("Steel", inc=False)]}}
    before = copy.deepcopy(data)
    engine = _Engine(data)
    staged = []
    engine.stage_update = lambda **kw: staged.append(kw)
    page = MaterialEmissions(controller=FakeController(engine))
    page.on_refresh()
    page.validate()
    page.get_data()
    t = page.excluded_table
    reasons = {t.item(r, 1).text(): t.item(r, 7).text() for r in range(t.rowCount())}
    page.deleteLater()
    assert staged == []
    assert data == before
    assert reasons == {"Rebar": "Suspicious Data", "Sand": "Incomplete Data",
                       "Steel": "Manually Excluded"}
    assert page.included_table.rowCount() == 1


# --- what is saved, and what is shown ----------------------------------------

@pytest.mark.parametrize("item,reason", [
    (it("Concrete"), ""),
    (it("Concrete", inc=False), REASON_EXCLUDED),
    (it("Sand", ef=None), REASON_INCOMPLETE),
    (it("Rebar", unit="t", den="m3", cf=1), REASON_SUSPICIOUS),  # still ticked: not counted
    (it("Rebar", unit="t", den="m3", cf=1, conf=True), ""),
    (it("Rebar", unit="t", den="", conf=True), REASON_SUSPICIOUS),  # no carbon unit: never confirmed
])
def test_carbon_reason(item, reason):
    assert carbon_reason(item) == reason


@pytest.mark.parametrize("change", [
    {"unit": "kg"},                                               # material unit
    {"carbon_emissions": {"value": 100, "unit": "m2", "src": ""}},  # carbon unit
    {"cf": {"t": {"m3": 1, "kg": 1000}}},                          # same, plus another kind: still holds
    {"cf": {"t": {"m3": 2}}},                                      # the factor
])
def test_confirmation_holds_only_for_what_was_confirmed(change):
    """Whichever page changes the units or factor (Construction Works,
    Transport, End-of-life, Excel), a confirmation of the old ones no longer counts."""
    item = it("Rebar", unit="t", den="m3", cf=1, conf=True)
    item["values"].update(change)
    still = change == {"cf": {"t": {"m3": 1, "kg": 1000}}}
    assert (item["state"]["carbon_conversion_confirmed"] == conversion_key(item["values"])) is still


def test_report_agrees_with_the_page(qapp):
    items = [it("Concrete"), it("Rebar", unit="t", den="m3", cf=1), it("Sand", ef=None),
             it("Steel", inc=False), it("Bare", unit="t", den="", conf=True)]
    page = MaterialEmissions(controller=_Ctl(copy.deepcopy({"str_foundation": {"Pile": items}})))
    result = page._compute()
    page.deleteLater()
    included, excluded = collect_for_emissions({"str_foundation": {"Pile": copy.deepcopy(items)}})
    key = ("Foundation", "Pile")
    assert [r["material"] for r in included[key]] == [i[4]["values"]["material_name"] for i in result["included_items"]]
    assert sum(r["total"] for r in included[key]) == result["total_carbon"]
    assert excluded[key] == [(i[4]["values"]["material_name"], i[5]) for i in result["excluded_items"]]


@pytest.fixture
def shown(qapp):
    """Makes the page, shown (its buttons are clicked only when it is), from
    a saving project with Pile = items; hides and deletes it after."""
    pages = []

    def make(*items):
        eng = StoreEngine({"str_foundation": {"Pile": [copy.deepcopy(i) for i in items]}})
        ctl = SignalController(eng)
        page = MaterialEmissions(controller=ctl)
        page.show()
        qapp.processEvents()
        pages.append(page)
        return eng, ctl, page
    yield make
    for page in pages:
        page.hide()
        page.deleteLater()


def _count_rebuilds(page, monkeypatch):
    built = []
    original = page.on_refresh
    monkeypatch.setattr(page, "on_refresh", lambda: (built.append(1), original()))
    return built


def _rows(table, col=1):
    return [table.item(r, col).text() for r in range(table.rowCount())]


def _dialog(monkeypatch, values=None):
    """MaterialDialog stand-in: OK with values, Cancel when None. Returns
    the items it was opened with."""
    opened = []

    class Dialog:
        def __init__(self, comp_name, parent=None, data=None, **_):
            opened.append(copy.deepcopy(data))

        def exec(self):
            return values is not None

        def get_values(self):
            return values

    monkeypatch.setattr("three_ps_lcca_gui.gui.components.carbon_emission.widgets."
                        "material_emissions.MaterialDialog", Dialog)
    return opened


def test_exclude_then_include(qapp, shown, monkeypatch):
    eng, ctl, page = shown(it("Concrete"), it("Steel", unit="t", den="t"))
    built = _count_rebuilds(page, monkeypatch)
    sent = []
    ctl.chunk_updated.connect(sent.append)
    page._toggle_inclusion("str_foundation", "Pile", 0, False)
    qapp.processEvents()
    saved = eng.store["str_foundation"]["Pile"][0]
    assert saved["state"]["included_in_carbon_emission"] is False
    assert "exclusion_reason" not in saved["values"]  # the reason is worked out, never saved
    assert _rows(page.excluded_table) == ["Concrete"]
    assert _rows(page.excluded_table, 7) == [REASON_EXCLUDED]
    assert _rows(page.included_table) == ["Steel"]
    assert page.total_lbl.text() == f"{fmt_comma(page.get_data()['data']['total_kgCO2e'])} kgCO₂e"
    page._toggle_inclusion("str_foundation", "Pile", 0, True)
    qapp.processEvents()
    assert eng.store["str_foundation"]["Pile"][0]["state"]["included_in_carbon_emission"] is True
    assert _rows(page.included_table) == ["Concrete", "Steel"]
    assert page.excluded_table.rowCount() == 0
    assert page.total_lbl.text() == f"{fmt_comma(2000.0)} kgCO₂e"
    assert sent == ["str_foundation", "str_foundation"]  # other pages are told
    assert len(built) == 2  # one rebuild per click


def test_edit_after_exclude_opens_the_saved_item(qapp, shown, monkeypatch):
    """Edit right after Exclude opens the item as saved: excluded."""
    eng, ctl, page = shown(it("Concrete"))
    page._toggle_inclusion("str_foundation", "Pile", 0, False)
    qapp.processEvents()
    opened = _dialog(monkeypatch)
    page._open_emission_edit("str_foundation", "Pile", 0)
    assert opened[0]["state"]["included_in_carbon_emission"] is False


def test_edit_cancel_or_gone_saves_nothing(qapp, shown, monkeypatch):
    eng, ctl, page = shown(it("Concrete"))
    sent = []
    ctl.chunk_updated.connect(sent.append)
    before = copy.deepcopy(eng.store)
    opened = _dialog(monkeypatch)  # Cancel
    page._open_emission_edit("str_foundation", "Pile", 0)
    page._open_emission_edit("str_foundation", "Pile", 5)  # deleted since the table was built
    qapp.processEvents()
    assert len(opened) == 1 and sent == [] and eng.store == before


def test_confirming_a_suspicious_item_includes_it(qapp, shown, monkeypatch):
    rebar = it("Rebar", unit="t", den="m3", cf=1)
    eng, ctl, page = shown(rebar)
    assert _rows(page.excluded_table, 7) == [REASON_SUSPICIOUS]
    _dialog(monkeypatch, {"values": copy.deepcopy(rebar["values"]),
                          "state": {"included_in_carbon_emission": True}})
    page._open_emission_edit("str_foundation", "Pile", 0)
    qapp.processEvents()
    saved = eng.store["str_foundation"]["Pile"][0]
    assert saved["state"]["carbon_conversion_confirmed"] == conversion_key(saved["values"])
    assert _rows(page.included_table) == ["Rebar"]
    assert page.excluded_table.rowCount() == 0


def test_a_draft_confirms_nothing(qapp, shown, monkeypatch):
    """Edit saved with Include unticked runs no unit check, so it confirms
    nothing: Include afterwards still shows the item as Suspicious Data."""
    rebar = it("Rebar", unit="t", den="m3", cf=1)
    eng, ctl, page = shown(rebar)
    _dialog(monkeypatch, {"values": copy.deepcopy(rebar["values"]),
                          "state": {"included_in_carbon_emission": False}})
    page._open_emission_edit("str_foundation", "Pile", 0)
    page._toggle_inclusion("str_foundation", "Pile", 0, True)
    qapp.processEvents()
    assert eng.store["str_foundation"]["Pile"][0]["state"].get("carbon_conversion_confirmed") is None
    assert page.included_table.rowCount() == 0
    assert _rows(page.excluded_table, 7) == [REASON_SUSPICIOUS]


def test_confirming_without_a_carbon_unit_counts_nothing(qapp, shown, monkeypatch):
    """Edit saved as a draft (Include unticked, no carbon unit), then Include:
    the material stays out (Suspicious Data), on the page and in the report."""
    bare = it("Bare", unit="t", den="")
    eng, ctl, page = shown(bare)
    _dialog(monkeypatch, {"values": copy.deepcopy(bare["values"]),
                          "state": {"included_in_carbon_emission": False}})
    page._open_emission_edit("str_foundation", "Pile", 0)
    page._toggle_inclusion("str_foundation", "Pile", 0, True)
    qapp.processEvents()
    assert page.included_table.rowCount() == 0
    assert _rows(page.excluded_table, 7) == [REASON_SUSPICIOUS]
    included, excluded = collect_for_emissions(eng.store)
    assert not included and excluded[("Foundation", "Pile")] == [("Bare", REASON_SUSPICIOUS)]


def test_reads_keep_the_shown_data_current(qapp, shown, monkeypatch):
    """validate() and get_data() (Results) change nothing, so showing the
    page again does not rebuild it for nothing."""
    eng, ctl, page = shown(it("Concrete"), it("Rebar", unit="t", den="m3", cf=1))
    page.validate()
    page.get_data()
    built = _count_rebuilds(page, monkeypatch)
    page.hide()
    page.show()
    assert built == []


def test_change_made_while_hidden_shows_on_show(qapp, shown):
    eng, ctl, page = shown(it("Concrete"))
    page.hide()
    # Construction Works / Excel import changed it, no signal reached the page
    eng.store["str_foundation"]["Pile"][0]["values"]["carbon_emissions"]["value"] = 200
    page.show()
    qapp.processEvents()
    assert page.total_lbl.text() == f"{fmt_comma(2000.0)} kgCO₂e"


@pytest.mark.parametrize("visible", [True, False])
def test_project_reload_rebuilds(qapp, shown, monkeypatch, visible):
    """A reload or checkpoint restore rebuilds now when shown, else on the next show."""
    eng, ctl, page = shown(it("Concrete"))
    if not visible:
        page.hide()
    built = _count_rebuilds(page, monkeypatch)
    ctl.project_loaded.emit()
    assert len(built) == (1 if visible else 0)
    page.show()
    assert len(built) == 1


def test_fixed_suspicious_item_comes_back_included(qapp, shown):
    """The page never unticks a suspicious item, so once its factor is fixed
    in Construction Works it counts again without the user including it."""
    eng, ctl, page = shown(it("Rebar", unit="t", den="m3", cf=1))
    assert page.included_table.rowCount() == 0
    eng.store["str_foundation"]["Pile"][0]["values"] = it("Rebar", unit="t", den="m3", cf=0.4)["values"]
    page._refresh_if_changed()
    assert _rows(page.included_table) == ["Rebar"]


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


def test_negative_emission_factor_counts_without_a_warning(qapp):
    # wood stores carbon: only a negative total is worth checking
    assert run(qapp, it("Timber", ef=-500)) == [
        "Total material emission is negative (-5,000.00 kgCO₂e) - please verify the values",
    ]


def test_negative_item_positive_total_no_warning(qapp):
    assert run(qapp, it("Concrete", ef=1000), it("Timber", ef=-1)) == []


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

