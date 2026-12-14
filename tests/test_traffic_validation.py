"""Traffic Data page: validate() errors and warnings shown on the Results page.

Speed boundaries are worked out here from the IRC SP:30 speed formulas copied
from the core vehicle models, independently of the page's own speed check.
"""
import math
import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.gui.components.traffic_data import main as tmain  # noqa: E402
from three_ps_lcca_gui.gui.components.traffic_data.main import TrafficData  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


VEH_KEYS = [k for k, _ in tmain._VEHICLES]
LABEL = dict(tmain._VEHICLES)

ADT0_MSG = ("All Vehicles per Day values are 0 - road user cost calculations will be "
            "skipped; enter vehicle counts if road user costs should be included in the analysis")
NO_LANE = "Rerouting Road Configuration is not selected"
WIDTH0 = "Carriageway Width is 0"
CAP0 = "Road Hourly Capacity is 0"
SPEED = "give a speed of 0 or less"
ACC = "Vehicle accident percentages must total 100%"
SEV0 = "Accident Severity Distribution is not entered"
SEV = "Accident Severity Distribution (Minor + Major + Fatal) must total 100%"
PWR = "Power to Weight Ratio (PWR) for"
PEAK0 = "Traffic proportion is 0 for"
PEAK24 = "With 24 peak hours there are no off-peak hours"
NOPEAK_WARN = "Number of Peak Hours is 0 - please verify the value"
NO_WPI = "No WPI profile is selected"
WZM_GENERIC = tmain._WZM_REQUIRED
WZM = tmain._WZM_MSG


# ── Helpers ──────────────────────────────────────────────────────────────────


def _v(page):
    """validate() and check that no message appears twice."""
    res = page.validate()
    errs, warns = res["errors"], res["warnings"]
    allm = errs + warns
    assert len(allm) == len(set(allm)), f"duplicate messages: {allm}"
    return errs, warns


def _has(msgs, part):
    return [m for m in msgs if part in m]


def _set_vehicles(page, vpd=None, acc=None, pwr=None):
    vt = page._vehicle_table
    for k in VEH_KEYS:
        vt._vpd[k].setValue((vpd or {}).get(k, 0))
        vt._acc[k].setValue((acc or {}).get(k, 0.0))
    for k, v in (pwr or {}).items():
        vt._pwr[k].setValue(v)


def _set_severity_raw(page, minor, major, fatal):
    """Set the three severity boxes with no auto-balance (as a load would)."""
    for w, v in ((page.severity_minor, minor), (page.severity_major, major),
                 (page.severity_fatal, fatal)):
        w.blockSignals(True)
        w.setValue(v)
        w.blockSignals(False)


def _state(w):
    return w.property("validationState") or ""


@pytest.fixture
def page(qapp):
    """A Traffic Data page in INDIA mode filled with valid values."""
    p = TrafficData(controller=None)
    p.mode.setCurrentText("INDIA")
    p.alternate_road_carriageway.setCurrentText("Two Lane")
    _set_vehicles(
        p,
        vpd={k: 100 for k in VEH_KEYS},
        acc={"small_cars": 50.0, "hcv": 50.0},
        pwr={"hcv": 7.22, "mcv": 8.0},
    )
    _set_severity_raw(p, 60.0, 30.0, 10.0)
    p.road_roughness_mm_per_km.setValue(3000)
    p.road_rise_m_per_km.setValue(1.0)
    p.road_fall_m_per_km.setValue(1.0)
    p.additional_reroute_distance_km.setValue(5.0)
    p.additional_travel_time_min.setValue(10.0)
    p.crash_rate_accidents_per_million_km.setValue(2.0)
    p.work_zone_multiplier.setValue(1.0)
    p.num_peak_hours.setValue(2)
    for sb in p._peak_table._spinboxes:
        sb.setValue(8.0)
    yield p
    p.deleteLater()


def test_baseline_is_clean(page):
    assert _v(page) == ([], [])


# ── ADT = 0 ───────────────────────────────────────────────────────────────────


def _make_everything_bad(p):
    p.alternate_road_carriageway.setCurrentText(tmain._NONE_LANE)
    _set_severity_raw(p, 0, 0, 0)
    p.additional_reroute_distance_km.setValue(0)
    p.additional_travel_time_min.setValue(0)
    p.crash_rate_accidents_per_million_km.setValue(0)
    p.work_zone_multiplier.setValue(0)
    p.road_rise_m_per_km.setValue(5000)
    p.road_roughness_mm_per_km.setValue(99000)
    p.num_peak_hours.setValue(0)
    p._vehicle_table._acc["small_cars"].setValue(10)


def test_adt0_only_one_warning_even_with_bad_fields(page):
    _make_everything_bad(page)
    _set_vehicles(page)  # all 0
    errs, warns = _v(page)
    assert errs == []
    assert warns == [ADT0_MSG]


def test_adt0_clears_borders_left_by_earlier_run(page):
    _make_everything_bad(page)
    page.alternate_road_carriageway.setCurrentText("Expressway")  # width 0 -> error
    page.hourly_capacity.setValue(0)
    page._vehicle_table._acc["hcv"].setValue(0)                    # acc total wrong
    errs, warns = _v(page)
    assert errs and warns
    assert _state(page.carriage_width_in_m) == "error"
    assert _state(page.work_zone_multiplier) == "error"
    assert _state(page.additional_reroute_distance_km) == "warning"
    assert _state(page._vehicle_table) == "error"

    _set_vehicles(page)
    _v(page)
    for f in tmain.TRAFFIC_FIELDS:
        if isinstance(f, tmain.FieldDef):
            w = getattr(page, f.key)
            assert _state(w) == "", f"{f.key} kept border {_state(w)!r}"
            assert w.styleSheet() == "", f"{f.key} kept inline style"
    assert _state(page._vehicle_table) == ""


def test_adt0_still_shows_wpi_errors(page):
    _set_vehicles(page)
    page._wpi_selector._current = None
    errs, warns = _v(page)
    assert warns == [ADT0_MSG]
    assert len(errs) == 1 and errs[0].startswith(NO_WPI)


def test_adt0_still_shows_wpi_zero(page):
    _set_vehicles(page)
    page._wpi_table._spinboxes[(1, 0)].setValue(0.0)
    errs, warns = _v(page)
    assert warns == [ADT0_MSG]
    assert len(errs) == 1 and "has 1 value of 0" in errs[0]


# ── Configuration / width / capacity ─────────────────────────────────────────


def test_no_configuration_is_exactly_one_error(page):
    page.alternate_road_carriageway.setCurrentText(tmain._NONE_LANE)
    assert page.carriage_width_in_m.value() == 0
    assert page.hourly_capacity.value() == 0
    errs, warns = _v(page)
    assert errs == [e for e in errs if e.startswith(NO_LANE)] and len(errs) == 1
    assert not _has(errs, WIDTH0) and not _has(errs, CAP0) and not _has(errs, SPEED)
    assert warns == []
    assert _state(page.alternate_road_carriageway) == "error"
    assert _state(page.carriage_width_in_m) == ""
    assert _state(page.hourly_capacity) == ""


def test_expressway_width_zero_is_error(page):
    page.alternate_road_carriageway.setCurrentText("Expressway")
    assert page.carriage_width_in_m.isEnabled()
    page.carriage_width_in_m.setValue(0)
    errs, _ = _v(page)
    assert len(_has(errs, WIDTH0)) == 1
    assert not _has(errs, SPEED)  # no speed check without a width
    assert _state(page.carriage_width_in_m) == "error"
    page.carriage_width_in_m.setValue(20)
    assert _v(page) == ([], [])
    assert _state(page.carriage_width_in_m) == ""


def test_capacity_zero_is_error(page):
    page.hourly_capacity.setValue(0)
    errs, _ = _v(page)
    assert errs == [e for e in errs if e.startswith(CAP0)] and len(errs) == 1
    assert _state(page.hourly_capacity) == "error"
    page.hourly_capacity.setValue(1200)
    assert _v(page) == ([], [])
    assert _state(page.hourly_capacity) == ""


# ── Speed check ──────────────────────────────────────────────────────────────

# (a, b, c, d): V = a - b*RF - c*(RG - off) + d*W, copied from the core models
# off = 2000 for SL/IL/2L, 0 for 4L/6L/8L/EW
_F = {
    "small_cars": {"SL": (66.44, .6922, .002874, 0), "IL": (73.16, .7298, .002231, 0),
                   "2L": (81.19, .7892, .001891, 0), "4L": (100.625, .394, .00330, 0),
                   "6L": (101.065, .386, .00323, 0), "8L": (103.517, .386, .00323, 0),
                   "EW": (93.71, .386, .00323, .701)},
    "big_cars": {"SL": (67.04, .6984, .002956, 0), "IL": (73.82, .7364, .002251, 0),
                 "2L": (81.92, .7963, .001915, 0), "4L": (100.625, .394, .00330, 0),
                 "6L": (104.159, .398, .00333, 0), "8L": (107.743, .402, .00337, 0),
                 "EW": (97.53, .402, .00337, .729)},
    "two_wheelers": {"SL": (52.91, .6922, .002874, 0), "IL": (58.86, .7298, .002231, 0),
                     "2L": (59.71, .7892, .001891, 0), "4L": (78.57, .7235, .001729, 0),
                     "6L": (81.35, .7235, .001729, 0), "8L": (82.73, .7235, .001729, 0),
                     "EW": (77.19, .7235, .001729, .396)},
    "buses": {"SL": (47.25, .3698, .00165, 0), "IL": (52.65, .4031, .00123, 0),
              "2L": (54.23, .4111, .00098, 0), "4L": (75.43, .214, .00198, 0),
              "6L": (77.58, .214, .00198, 0), "8L": (79.73, .214, .00198, 0),
              "EW": (71.13, .214, .00198, .614)},
    "lcv": {"SL": (49.87, .4447, .00088, 0), "IL": (53.70, .4788, .00095, 0),
            "2L": (57.41, .5119, .00102, 0), "4L": (74.897, .163, .0031, 0),
            "6L": (77.036, .163, .0031, 0), "8L": (79.174, .163, .0031, 0),
            "EW": (70.620, .163, .0031, .611)},
    "hcv": {"SL": (48.29, .4306, .00086, 0), "IL": (53.12, .4736, .00094, 0),
            "2L": (56.52, .5040, .00100, 0), "4L": (75.15, .6487, .001285, 0),
            "6L": (77.17, .6487, .001285, 0), "8L": (79.19, .6487, .001285, 0),
            "EW": (71.11, .6487, .001285, .577)},
    "mcv": {"SL": (38.27, .3412, .00068, 0), "IL": (42.01, .3753, .00074, 0),
            "2L": (44.79, .3994, .00079, 0), "4L": (74.16, .6405, .00128, 0),
            "6L": (76.60, .6405, .00128, 0), "8L": (79.03, .6405, .00128, 0),
            "EW": (69.29, .6405, .00128, .696)},
}
_CORE = {"ordinary_buses": "buses", "deluxe_buses": "buses"}
# GUI lane name -> (velocity class, width used in the test)
_LANES = {
    "Single Lane": ("SL", 3.75), "Intermediate Lane": ("IL", 5.5), "Two Lane": ("2L", 7.0),
    "Four Lane": ("4L", 14.0), "Six Lane": ("6L", 21.0), "Eight Lane": ("8L", 28.0),
    "Expressway": ("EW", 20.0),
}
EW_WIDTH = 20.0


def _speed(veh, vclass, rf, rg, w):
    a, b, c, d = _F[_CORE.get(veh, veh)][vclass]
    off = 2000 if vclass in ("SL", "IL", "2L") else 0
    return a - b * rf - c * (rg - off) + d * w


def _rf0(veh, vclass, rg, w):
    """Rise + fall at which the speed reaches 0."""
    _, b, _, _ = _F[_CORE.get(veh, veh)][vclass]
    return _speed(veh, vclass, 0, rg, w) / b


def _rg0(veh, vclass, w):
    """Roughness at which the speed reaches 0 with a flat road."""
    _, _, c, _ = _F[_CORE.get(veh, veh)][vclass]
    off = 2000 if vclass in ("SL", "IL", "2L") else 0
    a, _, _, d = _F[_CORE.get(veh, veh)][vclass]
    return off + (a + d * w) / c


def _only(page, lane, veh):
    page.alternate_road_carriageway.setCurrentText(lane)
    if lane == "Expressway":
        page.carriage_width_in_m.setValue(EW_WIDTH)
    _set_vehicles(page, vpd={veh: 1000}, acc={veh: 100.0}, pwr={"hcv": 7.22, "mcv": 8.0})


def _slow_list(errs):
    hits = _has(errs, SPEED)
    assert len(hits) <= 1, hits
    if not hits:
        return None
    m = re.search(r"less for (.*) on the ", hits[0])
    assert m, hits[0]
    return m.group(1).split(", ")


ALL_CASES = [(lane, veh) for lane in _LANES for veh in VEH_KEYS]


@pytest.mark.filterwarnings("ignore::UserWarning")
def test_formula_table_matches_core():
    """Cross-check the copied formulas against the core models."""
    for lane, (vclass, w) in _LANES.items():
        code = tmain._BY_NAME[lane]["code"]
        for veh in VEH_KEYS:
            core_key = _CORE.get(veh, veh)
            for rf, rg in ((0, 2000), (10, 4000), (3.5, 2500)):
                inp = {
                    "vehicle_type": core_key, "carriageway_width": w,
                    "rg_roughness_factor": rg, "fl_fall_factor": rf / 2,
                    "rs_rise_factor": rf / 2, "lane_type": code,
                    "rf_rise_and_fall_factor": rf,
                    "power_weight_ratio_pwr": tmain._DEFAULT_PWR.get(veh),
                }
                got = tmain.VOC_MODELS[core_key].compute_voc(inp)["velocity"]["value"]
                assert got == pytest.approx(_speed(veh, vclass, rf, rg, w)), (lane, veh)


@pytest.mark.parametrize("lane,veh", ALL_CASES)
def test_speed_boundary_rise_fall(page, lane, veh):
    vclass, w = _LANES[lane]
    _only(page, lane, veh)
    w = page.carriage_width_in_m.value()
    rg = 2000
    page.road_roughness_mm_per_km.setValue(rg)
    rf0 = _rf0(veh, vclass, rg, w)
    assert 0 < rf0 < 2 * 9999

    # just below: speed > 0, no speed error
    lo = rf0 - 0.02
    page.road_rise_m_per_km.setValue(lo / 2)
    page.road_fall_m_per_km.setValue(lo / 2)
    assert _speed(veh, vclass, page.road_rise_m_per_km.value()
                  + page.road_fall_m_per_km.value(), rg, w) > 0
    errs, _ = _v(page)
    assert _slow_list(errs) is None, errs

    # just above: speed < 0, this vehicle is named
    hi = rf0 + 0.02
    page.road_rise_m_per_km.setValue(hi / 2)
    page.road_fall_m_per_km.setValue(hi / 2)
    assert _speed(veh, vclass, page.road_rise_m_per_km.value()
                  + page.road_fall_m_per_km.value(), rg, w) < 0
    errs, _ = _v(page)
    assert _slow_list(errs) == [LABEL[veh]], errs
    assert lane in _has(errs, SPEED)[0]


@pytest.mark.parametrize("lane,veh", ALL_CASES)
def test_speed_boundary_roughness(page, lane, veh):
    vclass, _ = _LANES[lane]
    _only(page, lane, veh)
    w = page.carriage_width_in_m.value()
    page.road_rise_m_per_km.setValue(0)
    page.road_fall_m_per_km.setValue(0)
    rg0 = _rg0(veh, vclass, w)
    lo, hi = math.ceil(rg0) - 1, math.floor(rg0) + 1
    if hi > page.road_roughness_mm_per_km.maximum():
        pytest.skip(f"speed stays above 0 up to the roughness maximum ({rg0:.0f})")

    page.road_roughness_mm_per_km.setValue(lo)
    assert _speed(veh, vclass, 0, lo, w) > 0
    errs, _ = _v(page)
    assert _slow_list(errs) is None, errs

    page.road_roughness_mm_per_km.setValue(hi)
    assert _speed(veh, vclass, 0, hi, w) < 0
    errs, _ = _v(page)
    assert _slow_list(errs) == [LABEL[veh]], errs


def test_speed_lists_right_vehicles_in_order(page):
    # Single Lane, RF = 100, RG = 2000: cars and two-wheelers <= 0, others > 0
    page.alternate_road_carriageway.setCurrentText("Single Lane")
    page.road_roughness_mm_per_km.setValue(2000)
    page.road_rise_m_per_km.setValue(60)
    page.road_fall_m_per_km.setValue(40)
    expect = [LABEL[k] for k in VEH_KEYS if _speed(k, "SL", 100, 2000, 3.75) <= 0]
    assert expect == ["Small Car", "Big Car", "Two Wheeler"]
    errs, _ = _v(page)
    assert _slow_list(errs) == expect
    msg = _has(errs, SPEED)[0]
    assert "(100 m/km)" in msg and "(2000 mm/km)" in msg and "Single Lane" in msg


def test_speed_ignores_vehicles_without_traffic(page):
    page.alternate_road_carriageway.setCurrentText("Single Lane")
    page.road_roughness_mm_per_km.setValue(2000)
    page.road_rise_m_per_km.setValue(50)
    page.road_fall_m_per_km.setValue(50)
    _set_vehicles(page, vpd={"big_cars": 10, "lcv": 10}, acc={"lcv": 100.0},
                  pwr={"hcv": 7.22, "mcv": 8.0})
    errs, _ = _v(page)
    assert _slow_list(errs) == ["Big Car"]
    _set_vehicles(page, vpd={"lcv": 10}, acc={"lcv": 100.0})
    errs, _ = _v(page)
    assert _slow_list(errs) is None


@pytest.mark.parametrize("bus", ["ordinary_buses", "deluxe_buses"])
def test_buses_use_core_bus_model(page, bus):
    rf0 = _rf0("buses", "SL", 2000, 3.75)
    page.alternate_road_carriageway.setCurrentText("Single Lane")
    page.road_roughness_mm_per_km.setValue(2000)
    page.road_rise_m_per_km.setValue(rf0 + 0.05)
    page.road_fall_m_per_km.setValue(0)
    _set_vehicles(page, vpd={"ordinary_buses": 5, "deluxe_buses": 5}, acc={bus: 100.0})
    errs, _ = _v(page)
    assert _slow_list(errs) == ["Ordinary Buses", "Deluxe Buses"]
    _set_vehicles(page, vpd={bus: 5}, acc={bus: 100.0})
    errs, _ = _v(page)
    assert _slow_list(errs) == [LABEL[bus]]


@pytest.mark.parametrize("veh", ["hcv", "mcv"])
def test_speed_check_with_pwr_zero(page, veh):
    """PWR 0 gives the PWR error, and the speed check still runs (no crash)."""
    page.alternate_road_carriageway.setCurrentText("Two Lane")
    page.road_roughness_mm_per_km.setValue(2000)
    _set_vehicles(page, vpd={veh: 10}, acc={veh: 100.0}, pwr={veh: 0.0})
    errs, _ = _v(page)
    assert len(_has(errs, PWR)) == 1 and _slow_list(errs) is None
    rf0 = _rf0(veh, "2L", 2000, 7.0)
    page.road_rise_m_per_km.setValue(rf0 + 0.05)
    errs, _ = _v(page)
    assert len(_has(errs, PWR)) == 1
    assert _slow_list(errs) == [LABEL[veh]]


def test_extreme_geometry_does_not_crash(page):
    """Maximum rise/fall/roughness with every vehicle: one speed error, no exception."""
    for lane in _LANES:
        page.alternate_road_carriageway.setCurrentText(lane)
        if lane == "Expressway":
            page.carriage_width_in_m.setValue(EW_WIDTH)
        page.road_roughness_mm_per_km.setValue(page.road_roughness_mm_per_km.maximum())
        page.road_rise_m_per_km.setValue(page.road_rise_m_per_km.maximum())
        page.road_fall_m_per_km.setValue(page.road_fall_m_per_km.maximum())
        errs, _ = _v(page)
        assert _slow_list(errs) == [LABEL[k] for k in VEH_KEYS], lane


# ── Vehicle accident % ───────────────────────────────────────────────────────


@pytest.mark.parametrize("second,ok", [
    (49.9, True), (50.0, True), (50.1, True), (50.2, False), (49.8, False), (0.0, False),
])
def test_vehicle_accident_tolerance(page, second, ok):
    _set_vehicles(page, vpd={k: 100 for k in VEH_KEYS},
                  acc={"small_cars": 50.0, "lcv": second}, pwr={"hcv": 7.22, "mcv": 8.0})
    errs, _ = _v(page)
    hits = _has(errs, ACC)
    if ok:
        assert hits == []
        assert _state(page._vehicle_table) == ""
    else:
        assert len(hits) == 1 and f"now {50.0 + second:.1f}%" in hits[0]
        assert _state(page._vehicle_table) == "error"


# ── Severity ─────────────────────────────────────────────────────────────────


def test_severity_all_zero(page):
    _set_severity_raw(page, 0, 0, 0)
    errs, _ = _v(page)
    assert len(_has(errs, SEV0)) == 1 and not _has(errs, SEV)


@pytest.mark.parametrize("vals,total", [
    ((50, 30, 10), "90.0"), ((60, 30, 20), "110.0"), ((0, 0, 0.01), "0.0"),
])
def test_severity_bad_total_raw(page, vals, total):
    _set_severity_raw(page, *vals)
    errs, _ = _v(page)
    hits = _has(errs, SEV)
    assert len(hits) == 1 and f"now {total}%" in hits[0], errs


def test_severity_bad_total_via_load_data(page):
    """A project file with Minor + Major + Fatal = 90 must be reported as 90%."""
    data = page.collect_data()
    data.update(severity_minor=50.0, severity_major=30.0, severity_fatal=10.0)
    page.load_data(data)
    got = (page.severity_minor.value(), page.severity_major.value(),
           page.severity_fatal.value())
    errs, _ = _v(page)
    assert got == (50.0, 30.0, 10.0), f"load changed the values to {got}"
    assert len(_has(errs, SEV)) == 1 and "now 90.0%" in _has(errs, SEV)[0]


def test_severity_auto_balance_gives_100(page):
    page.severity_minor.setValue(70)
    total = (page.severity_minor.value() + page.severity_major.value()
             + page.severity_fatal.value())
    assert total == pytest.approx(100)
    errs, _ = _v(page)
    assert not _has(errs, SEV) and not _has(errs, SEV0)


# ── PWR ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("veh,label", [("hcv", "HCV"), ("mcv", "MCV")])
def test_pwr_zero_with_traffic(page, veh, label):
    page._vehicle_table._pwr[veh].setValue(0.0)
    errs, _ = _v(page)
    hits = _has(errs, PWR)
    assert len(hits) == 1 and f"for {label} is 0" in hits[0]
    assert not any("Passenger" in m for m in errs)


@pytest.mark.parametrize("veh", ["hcv", "mcv"])
def test_pwr_zero_without_traffic_is_fine(page, veh):
    page._vehicle_table._pwr[veh].setValue(0.0)
    page._vehicle_table._vpd[veh].setValue(0)
    errs, _ = _v(page)
    assert not _has(errs, PWR)


def test_pwr_both_zero_two_errors(page):
    page._vehicle_table._pwr["hcv"].setValue(0.0)
    page._vehicle_table._pwr["mcv"].setValue(0.0)
    errs, _ = _v(page)
    hits = _has(errs, PWR)
    assert len(hits) == 2
    assert "HCV" in hits[0] and "MCV" in hits[1]


# ── Peak hours ───────────────────────────────────────────────────────────────


def test_zero_peak_hours(page):
    page.num_peak_hours.setValue(0)
    errs, warns = _v(page)
    assert errs == []
    assert warns == [NOPEAK_WARN]


def test_peak_zero_shares_listed(page):
    page.num_peak_hours.setValue(4)
    page._peak_table.load_from_dict(
        {"peak_hour_1": 0.0, "peak_hour_2": 0.05, "peak_hour_3": 0.0, "peak_hour_4": 0.0})
    errs, _ = _v(page)
    hits = _has(errs, PEAK0)
    assert len(hits) == 1
    assert "Peak Hour 1, Peak Hour 3, Peak Hour 4 -" in hits[0]
    assert "Peak Hour 2" not in hits[0]


def test_peak_load_over_100_is_capped(page):
    """A file with peak shares over 100% loads with a total of 100% or less
    and gives no peak error."""
    page.num_peak_hours.setValue(2)
    page._peak_table.load_from_dict({"peak_hour_1": 0.7, "peak_hour_2": 0.6})
    vals = page._peak_table.collect_to_dict().values()
    assert sum(vals) <= 1.0 + 1e-6
    assert all(v > 0 for v in vals)
    errs, _ = _v(page)
    assert not _has(errs, PEAK0) and not _has(errs, PEAK24)
    assert not any("Peak" in e or "peak" in e for e in errs), errs


def _fresh_24(page):
    # via 0 hours, so the rebuild starts from no old values
    page.num_peak_hours.setValue(0)
    page.num_peak_hours.setValue(24)


def test_24_hours_under_100(page):
    _fresh_24(page)
    page._peak_table.load_from_dict({f"peak_hour_{i}": 0.04 for i in range(1, 25)})
    errs, _ = _v(page)
    hits = _has(errs, PEAK24)
    assert len(hits) == 1 and "now 96.0%" in hits[0]


def test_24_hours_exactly_100(page):
    _fresh_24(page)
    d = {f"peak_hour_{i}": 0.04 for i in range(1, 21)}
    d.update({f"peak_hour_{i}": 0.05 for i in range(21, 25)})
    page._peak_table.load_from_dict(d)
    errs, _ = _v(page)
    assert not _has(errs, PEAK24) and not _has(errs, PEAK0)


def test_23_hours_under_100_is_fine(page):
    page.num_peak_hours.setValue(23)
    page._peak_table.load_from_dict({f"peak_hour_{i}": 0.04 for i in range(1, 24)})
    errs, _ = _v(page)
    assert not _has(errs, PEAK24)


def test_raising_peak_count_reports_zero_rows(page):
    """Going from 2 hours at 8% to 24 through the spin box: the table keeps
    its total at 100% or less, so rows it can't fill are 0% - and each peak
    hour the user asked for must carry traffic, so that is an error."""
    page.num_peak_hours.setValue(24)
    vals = [sb.value() for sb in page._peak_table._spinboxes]
    assert sum(vals) <= 100 + 1e-6
    errs, _ = _v(page)
    assert _has(errs, PEAK0)
    assert _has(errs, "With 24 peak hours")


def test_load_keeps_peak_values(page):
    """Loading saved shares must not rewrite them."""
    page.num_peak_hours.setValue(3)
    page._peak_table.load_from_dict(
        {"peak_hour_1": 0.10, "peak_hour_2": 0.12, "peak_hour_3": 0.09})
    assert [sb.value() for sb in page._peak_table._spinboxes] == [10.0, 12.0, 9.0]


# ── WPI ──────────────────────────────────────────────────────────────────────


def test_no_wpi_profile(page):
    page._wpi_selector._current = None
    errs, _ = _v(page)
    assert errs == [e for e in errs if e.startswith(NO_WPI)] and len(errs) == 1


def test_wpi_one_zero_singular(page):
    name = page._wpi_selector.current_profile().name
    page._wpi_table._spinboxes[(1, 0)].setValue(0.0)
    errs, _ = _v(page)
    assert len(errs) == 1
    assert errs[0].startswith(f"WPI profile '{name}' has 1 value of 0 - ")
    assert "1 values" not in errs[0]


def test_wpi_many_zeros_one_line(page):
    t = page._wpi_table
    t._spinboxes[(1, 0)].setValue(0.0)   # common column: one value
    t._spinboxes[(1, 1)].setValue(0.0)   # common column: one value
    t._checkboxes[2].setChecked(False)   # per-vehicle column
    for row in (1, 3, 5):
        t._spinboxes[(row, 2)].setValue(0.0)
    errs, _ = _v(page)
    assert len(errs) == 1
    assert "has 5 values of 0" in errs[0]


def test_wpi_no_profile_takes_precedence_over_zero(page):
    page._wpi_table._spinboxes[(1, 0)].setValue(0.0)
    page._wpi_selector._current = None
    errs, _ = _v(page)
    assert len(errs) == 1 and errs[0].startswith(NO_WPI)


# ── Work Zone Multiplier ─────────────────────────────────────────────────────


def test_wzm_zero_specific_message(page):
    page.work_zone_multiplier.setValue(0)
    errs, warns = _v(page)
    assert errs == [WZM]
    assert WZM_GENERIC not in errs
    assert not any("Work Zone" in w for w in warns)
    assert _state(page.work_zone_multiplier) == "error"


def test_wzm_tiny_value_warning_not_claiming_zero(page):
    """0.0005 is not 0; any warning must not say it is."""
    page.work_zone_multiplier.setValue(0.0005)
    errs, warns = _v(page)
    assert errs == []
    assert not any("is 0" in w for w in warns), warns


# ── Distance / time / crash rate ─────────────────────────────────────────────


@pytest.mark.parametrize("field,value,expect", [
    ("additional_reroute_distance_km", 0,
     "Rerouting Distance is 0 - please verify the value"),
    ("additional_reroute_distance_km", 1000.5,
     "Rerouting Distance is above 1000 km - please verify the value"),
    ("additional_travel_time_min", 0, "Rerouting Time is 0 - please verify the value"),
    ("additional_travel_time_min", 1000.5,
     "Rerouting Time is above 1000 min - please verify the value"),
    ("crash_rate_accidents_per_million_km", 0, "Crash Rate is 0 - please verify the value"),
    ("crash_rate_accidents_per_million_km", 10000.5,
     "Crash Rate is above 10,000 - please verify the value"),
])
def test_range_warnings(page, field, value, expect):
    getattr(page, field).setValue(value)
    errs, warns = _v(page)
    assert errs == []
    assert warns == [expect]
    assert _state(getattr(page, field)) == "warning"


@pytest.mark.parametrize("field,value", [
    ("additional_reroute_distance_km", 1000), ("additional_travel_time_min", 1000),
    ("crash_rate_accidents_per_million_km", 10000), ("additional_reroute_distance_km", 0.01),
])
def test_range_limits_inclusive(page, field, value):
    getattr(page, field).setValue(value)
    assert _v(page) == ([], [])


RISE0 = "Road Rise is 0 or unusually high - please verify the value"
FALL0 = "Road Fall is 0 or unusually high - please verify the value"


@pytest.mark.parametrize("rise,fall,expect", [
    (0, 1, [RISE0]), (1, 0, [FALL0]), (0, 0, [RISE0, FALL0]), (0.01, 0.01, []),
])
def test_rise_and_fall_zero_warn_with_traffic(page, rise, fall, expect):
    page.road_rise_m_per_km.setValue(rise)
    page.road_fall_m_per_km.setValue(fall)
    errs, warns = _v(page)
    assert errs == []
    assert warns == expect
    assert _state(page.road_rise_m_per_km) == ("warning" if RISE0 in expect else "")
    assert _state(page.road_fall_m_per_km) == ("warning" if FALL0 in expect else "")


def test_rise_and_fall_zero_no_warning_without_traffic(page):
    page.road_rise_m_per_km.setValue(0)
    page.road_fall_m_per_km.setValue(0)
    _v(page)  # leaves orange borders
    _set_vehicles(page)
    errs, warns = _v(page)
    assert errs == [] and warns == [ADT0_MSG]
    assert _state(page.road_rise_m_per_km) == ""
    assert _state(page.road_fall_m_per_km) == ""


# ── GLOBAL mode ──────────────────────────────────────────────────────────────


def test_global_cost_zero_warning(page):
    _make_everything_bad(page)
    page.mode.setCurrentText("GLOBAL")
    page.road_user_cost_per_day.setValue(0)
    errs, warns = _v(page)
    assert errs == []
    assert len(warns) == 1 and warns[0].startswith("Road User Cost per Day is 0")
    assert _state(page.road_user_cost_per_day) == "warning"
    page.road_user_cost_per_day.setValue(1000)
    assert _v(page) == ([], [])
    assert _state(page.road_user_cost_per_day) == ""


# ── Repeated calls / border clearing ─────────────────────────────────────────


def test_repeated_validate_is_stable(page):
    _make_everything_bad(page)
    page.hourly_capacity.setValue(0)
    first = _v(page)
    for _ in range(3):
        assert _v(page) == first


def test_borders_clear_when_fixed(page):
    page.hourly_capacity.setValue(0)
    page.additional_travel_time_min.setValue(0)
    page.work_zone_multiplier.setValue(0)
    page._vehicle_table._acc["hcv"].setValue(10)
    _v(page)
    assert _state(page.hourly_capacity) == "error"
    assert _state(page.additional_travel_time_min) == "warning"
    assert _state(page.work_zone_multiplier) == "error"
    assert _state(page._vehicle_table) == "error"

    page.hourly_capacity.setValue(1200)
    page.additional_travel_time_min.setValue(10)
    page.work_zone_multiplier.setValue(1)
    page._vehicle_table._acc["hcv"].setValue(50)
    assert _v(page) == ([], [])
    for w in (page.hourly_capacity, page.additional_travel_time_min,
              page.work_zone_multiplier, page._vehicle_table,
              page.alternate_road_carriageway, page.carriage_width_in_m):
        assert _state(w) == ""


def test_lane_border_clears_after_selecting(page):
    page.alternate_road_carriageway.setCurrentText(tmain._NONE_LANE)
    _v(page)
    assert _state(page.alternate_road_carriageway) == "error"
    page.alternate_road_carriageway.setCurrentText("Two Lane")
    assert _v(page) == ([], [])
    assert _state(page.alternate_road_carriageway) == ""


def test_switching_india_global_india_is_stable(page):
    page.hourly_capacity.setValue(0)
    before = _v(page)
    page.mode.setCurrentText("GLOBAL")
    _v(page)
    page.mode.setCurrentText("INDIA")
    assert _v(page) == before
