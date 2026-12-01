"""Financial Data page: validate() errors and warnings (blind, spec-driven).

Expected messages are built here from the spec, independently of the page.
"""
import itertools
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.gui.components.financial_data.main import FinancialData  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def page(qapp):
    p = FinancialData()
    yield p
    p.deleteLater()


HIGH_D = "Discount Rate exceeds 30%"
HIGH_I = "Inflation Rate exceeds 25%"
HIGH_R = "Interest Rate exceeds 35%"
PREFIXES = (HIGH_D, HIGH_I, HIGH_R)
ZERO_D = "Discount Rate is 0 - please verify the value"


def msg_a(i, d):
    return (f"Inflation Rate ({i:g}%) is higher than Discount Rate ({d:g}%), "
            "giving a negative real discount rate - please verify the values")


def msg_b(ratio):
    return (f"Interest Rate is 0 while part of the cost is financed "
            f"(Investment Ratio {ratio:g}) - please verify the value")


def msg_f(r, i):
    return f"Interest Rate ({r:g}%) is lower than Inflation Rate ({i:g}%) - please verify the values"


def expected(d, i, r, ratio):
    w = set()
    if d == 0:
        w.add(ZERO_D)
    if d > 30:
        w.add(HIGH_D)
    if i > 25:
        w.add(HIGH_I)
    if r > 35:
        w.add(HIGH_R)
    if i > d:
        w.add(msg_a(i, d))
    if ratio > 0 and r == 0:
        w.add(msg_b(ratio))
    if ratio > 0 and 0 < r < i:
        w.add(msg_f(r, i))
    return w


def normalise(warnings):
    out = set()
    for w in warnings:
        for p in PREFIXES:
            if w.startswith(p):
                out.add(p)
                break
        else:
            out.add(w)
    return out


def setv(page, d, i, r, ratio, order=("d", "i", "r", "ratio")):
    vals = {"d": (page.discount_rate, d), "i": (page.inflation_rate, i),
            "r": (page.interest_rate, r), "ratio": (page.investment_ratio, ratio)}
    for k in order:
        w, v = vals[k]
        w.setValue(v)


def actual_values(page):
    return (page.discount_rate.value(), page.inflation_rate.value(),
            page.interest_rate.value(), page.investment_ratio.value())


def check(page, d, i, r, ratio):
    setv(page, d, i, r, ratio)
    res = page.validate()
    assert res["errors"] == [], f"inputs {(d, i, r, ratio)}: errors {res['errors']}"
    warns = res["warnings"]
    assert len(warns) == len(set(warns)), f"duplicate warnings: {warns}"
    exp = expected(*actual_values(page))
    assert normalise(warns) == exp, (
        f"inputs {(d, i, r, ratio)}\n expected {sorted(exp)}\n actual   {sorted(warns)}")
    return res


# --- widget sanity ----------------------------------------------------------

def test_widget_ranges(page):
    for w in (page.discount_rate, page.inflation_rate, page.interest_rate):
        assert w.minimum() == 0 and w.maximum() == 100 and w.decimals() == 2
    assert page.investment_ratio.minimum() == 0
    assert page.investment_ratio.maximum() == 1
    assert page.investment_ratio.decimals() == 4


def test_result_shape(page):
    res = page.validate()
    assert set(res) >= {"errors", "warnings"}
    assert isinstance(res["errors"], list) and isinstance(res["warnings"], list)


# --- fixed scenarios --------------------------------------------------------

def test_all_zero(page):
    res = check(page, 0, 0, 0, 0)
    assert ZERO_D in res["warnings"]
    assert len(res["warnings"]) == 1


def test_all_zero_with_ratio(page):
    res = check(page, 0, 0, 0, 0.5)
    assert set(res["warnings"]) == {ZERO_D, msg_b(0.5)}


def test_all_max(page):
    res = check(page, 100, 100, 100, 1.0)
    assert normalise(res["warnings"]) == {HIGH_D, HIGH_I, HIGH_R}


def test_suggested_values_clean(page):
    page.investment_ratio.setValue(0.3)
    page.load_suggested_values()
    # investment ratio has no suggested value - it is left as the user set it
    assert actual_values(page) == pytest.approx((6.70, 5.15, 7.75, 0.3))
    assert "ceicdata.com" in page.discount_rate_source.text()
    assert "FP.CPI.TOTL.ZG" in page.inflation_rate_source.text()
    assert "nabfid.org" in page.interest_rate_source.text()
    assert page.investment_ratio_source.text() == ""
    res = page.validate()
    assert res == {"errors": [], "warnings": []} or (res["errors"] == [] and res["warnings"] == [])


def test_suggested_after_dirty_values(page):
    setv(page, 0, 99, 0, 1)
    assert page.validate()["warnings"]
    page.load_suggested_values()
    res = page.validate()
    assert res["errors"] == [] and res["warnings"] == []


def test_change_then_back(page):
    page.load_suggested_values()
    base = page.validate()
    page.inflation_rate.setValue(50)
    page.interest_rate.setValue(0)
    assert page.validate()["warnings"]
    page.inflation_rate.setValue(5.15)
    page.interest_rate.setValue(7.75)
    assert page.validate() == base


@pytest.mark.parametrize("d,exp_high", [(30, False), (30.01, True), (29.99, False), (100, True)])
def test_discount_high_boundary(page, d, exp_high):
    res = check(page, d, 0, 5, 0)
    assert any(w.startswith(HIGH_D) for w in res["warnings"]) is exp_high


@pytest.mark.parametrize("i,exp_high", [(25, False), (25.01, True), (24.99, False), (100, True)])
def test_inflation_high_boundary(page, i, exp_high):
    res = check(page, 100, i, 5, 0)
    assert any(w.startswith(HIGH_I) for w in res["warnings"]) is exp_high


@pytest.mark.parametrize("r,exp_high", [(35, False), (35.01, True), (34.99, False), (100, True)])
def test_interest_high_boundary(page, r, exp_high):
    res = check(page, 10, 5, r, 0)
    assert any(w.startswith(HIGH_R) for w in res["warnings"]) is exp_high


@pytest.mark.parametrize("d", [0, 0.01, 1, 6.7])
def test_discount_zero_warning_only_at_zero(page, d):
    res = check(page, d, 0, 5, 0)
    assert (ZERO_D in res["warnings"]) is (d == 0)


@pytest.mark.parametrize("d,i", [(5, 5), (0, 0), (5, 5.01), (5.01, 5), (0, 0.01), (100, 100), (30, 25.5)])
def test_inflation_vs_discount(page, d, i):
    res = check(page, d, i, 50, 0)
    has_a = any(w.startswith("Inflation Rate (") and "higher than Discount Rate" in w
                for w in res["warnings"])
    assert has_a is (i > d)


def test_a_exact_text(page):
    res = check(page, 4, 6.5, 10, 0)
    assert msg_a(6.5, 4) in res["warnings"]


@pytest.mark.parametrize("ratio", [0.0001, 0.5, 1.0])
def test_b_fires_with_any_ratio(page, ratio):
    res = check(page, 10, 5, 0, ratio)
    assert msg_b(ratio) in res["warnings"]
    assert not any("is lower than Inflation Rate" in w for w in res["warnings"])


def test_b_not_with_zero_ratio(page):
    res = check(page, 10, 5, 0, 0)
    assert not any("Interest Rate is 0" in w for w in res["warnings"])


@pytest.mark.parametrize("r,i,fires", [
    (0.01, 5, True), (4.99, 5, True), (5, 5, False), (5.01, 5, False), (0, 5, False),
])
def test_f_boundaries(page, r, i, fires):
    res = check(page, 10, i, r, 0.5)
    assert (msg_f(r, i) in res["warnings"]) is fires


@pytest.mark.parametrize("ratio", [0, 0.0001])
def test_f_requires_ratio(page, ratio):
    res = check(page, 10, 5, 2, ratio)
    assert (msg_f(2, 5) in res["warnings"]) is (ratio > 0)


def test_f_with_zero_inflation_never(page):
    res = check(page, 10, 0, 0.01, 1)
    assert not any("lower than Inflation" in w for w in res["warnings"])


# --- grid -------------------------------------------------------------------

RATES = [0, 0.01, 5, 6.7, 25, 25.01, 30, 30.01, 35, 35.01, 100]
RATIOS = [0, 0.0001, 0.5, 1.0]
GRID = list(itertools.product([0, 0.01, 5, 30, 30.01, 100],
                              [0, 0.01, 5, 25, 25.01, 100],
                              [0, 0.01, 4.99, 5, 35, 35.01, 100],
                              RATIOS))


@pytest.mark.parametrize("d,i,r,ratio", GRID)
def test_grid(page, d, i, r, ratio):
    check(page, d, i, r, ratio)


@pytest.mark.parametrize("d,i,r,ratio", [
    (0, 5, 0, 0.5), (0, 100, 0.01, 1), (5, 6, 0, 0.0001), (5, 6, 3, 0.0001),
    (31, 26, 36, 1), (31, 26, 20, 1), (6.7, 5.15, 7.75, 0.5), (1.23, 4.56, 2.34, 0.1234),
])
def test_order_independence(qapp, d, i, r, ratio):
    results = []
    for order in itertools.permutations(("d", "i", "r", "ratio")):
        p = FinancialData()
        setv(p, d, i, r, ratio, order)
        res = p.validate()
        results.append((res["errors"], sorted(res["warnings"])))
        p.deleteLater()
    assert all(x == results[0] for x in results), f"order dependence: {set(map(str, results))}"
    # also reuse one page and overwrite values from a different state
    p = FinancialData()
    setv(p, 100, 100, 100, 1)
    setv(p, d, i, r, ratio, ("ratio", "r", "i", "d"))
    res = p.validate()
    assert (res["errors"], sorted(res["warnings"])) == results[0]
    p.deleteLater()


# --- repetition / duplicates ------------------------------------------------

@pytest.mark.parametrize("vals", [(0, 0, 0, 0), (0, 100, 0, 1), (100, 100, 100, 1), (5, 6, 3, 0.5)])
def test_repeated_validate_identical(page, vals):
    setv(page, *vals)
    first = page.validate()
    for _ in range(5):
        again = page.validate()
        assert again["errors"] == first["errors"]
        assert again["warnings"] == first["warnings"]


def test_no_accumulation_across_value_changes(page):
    setv(page, 0, 100, 0, 1)
    page.validate()
    setv(page, 10, 5, 7, 0)
    res = page.validate()
    assert res["errors"] == [] and res["warnings"] == []


# --- source text fields -----------------------------------------------------

SOURCES = ["", " ", "x" * 5000, "RBI 2024", "<b>html</b>", "0", "-1", "\n\t", "üñí©ødé 😀"]


@pytest.mark.parametrize("text", SOURCES)
@pytest.mark.parametrize("vals", [(6.7, 5.15, 7.75, 0.5), (0, 100, 0, 1), (5, 6, 3, 0.5)])
def test_sources_do_not_affect(page, text, vals):
    setv(page, *vals)
    for f in (page.discount_rate_source, page.inflation_rate_source,
              page.interest_rate_source, page.investment_ratio_source):
        f.setText("")
    base = page.validate()
    for f in (page.discount_rate_source, page.inflation_rate_source,
              page.interest_rate_source, page.investment_ratio_source):
        f.setText(text)
    res = page.validate()
    assert res["errors"] == base["errors"] == []
    assert sorted(res["warnings"]) == sorted(base["warnings"])
