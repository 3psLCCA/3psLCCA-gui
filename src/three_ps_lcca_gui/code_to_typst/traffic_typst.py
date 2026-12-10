"""Traffic and road data: road fields (or the GLOBAL-mode road user cost),
average daily traffic, traffic diversion emissions, peak hour distribution
and the WPI tables (Appendix C)."""
from ..gui.components.traffic_data.main import _BY_CODE, _HAS_PWR, _VEHICLES, TRAFFIC_FIELDS
from ..gui.components.traffic_data.wpi_table import (
    _COLUMNS as _WPI_COLUMNS, _VEHICLES as _WPI_VEHICLES, _col_key,
)
from ..gui.components.utils.common_requested_data import (
    get_currency, get_diversion_emissions_data, get_traffic_and_road_data,
)
from .common_code import entered_value_block, fields_to_typst
from .html_to_typst import format_remarks_typst
from .typst_helpers import (
    DECIMAL_PLACES, DECIMAL_PLACES_RATIO, EMDASH, call, figure, num, rich_paragraph, s,
    simple_table, span, strong, table, to_float,
)

_R = "right"


def traffic_mode() -> str:
    try:
        return get_traffic_and_road_data().get("mode", "")
    except Exception:
        return ""


# ── Road fields ───────────────────────────────────────────────────────────────

def traffic_fields_to_typst(controller=None) -> str:
    data = dict(get_traffic_and_road_data())
    code = data.get("alternate_road_carriageway", "")
    data["alternate_road_carriageway"] = _BY_CODE.get(code, code)
    return fields_to_typst(TRAFFIC_FIELDS, data, "Traffic and Road Data", "tab:traffic_and_road_data")


def global_traffic_fields_to_typst(controller=None) -> str:
    """GLOBAL mode: the road user cost per day as entered, with its source."""
    entry = get_traffic_and_road_data().get("global_entry", {})
    cost = to_float(entry.get("road_user_cost_per_day"))
    source = (entry.get("source") or "").strip()
    comments = (entry.get("comments") or "").strip()
    cost_cell = call("strong", s(
        f"{EMDASH if cost is None else f'{cost:,.{DECIMAL_PLACES}f}'} {get_currency()}/day"))
    paragraph = rich_paragraph(
        s("For this project, the road user cost incurred during the construction phase "
          "has been assessed on a per-day basis. The total road user cost per day, "
          "accounting for delays, detours, and associated user inconveniences, is "),
        cost_cell,
        s("." + (f" This estimate is based on {source}." if source else " Source not mentioned.")
          + (f" {comments}" if comments else "")),
    )
    details = [("Road User Cost per Day", cost_cell),
               ("Source", s(source or "Not mentioned"))]
    if comments:
        details.append(("Comments", s(comments)))
    return entered_value_block(paragraph, details)


# ── Vehicles and peak hours ───────────────────────────────────────────────────

def vehicle_data_to_typst(controller=None) -> str:
    vehicle_data = get_traffic_and_road_data().get("vehicle_data", {})
    rows = []
    for key, label in _VEHICLES:
        v = vehicle_data.get(key, {})
        rows.append([s(label), num(v.get("vehicles_per_day", 0), 0),
                     num(v.get("accident_percentage", 0.0)),
                     num(v.get("pwr", 0.0)) if key in _HAS_PWR else s(EMDASH)])
    return simple_table(["Vehicle Type", "Vehicles / Day", "Accident (% of vehicles)", "PWR"],
                        rows, "Vehicle Traffic Data", "tab:vehicle_data",
                        aligns=["left", _R, _R, _R])


def peak_hour_distribution_to_typst(controller=None) -> str:
    data = get_traffic_and_road_data()
    peak = data.get("peak_hour_distribution", {})
    n = int(data.get("num_peak_hours", len(peak)) or 0)
    rows = []
    for i in range(1, n + 1):
        val = to_float(peak.get(f"peak_hour_{i}"))
        rows.append([s(f"Peak Hour {i}"), num(None if val is None else val * 100)])
    return simple_table(["Hour", "Traffic Proportion (%)"], rows,
                        "Peak Hour Traffic Distribution", "tab:peak_hour_distribution",
                        aligns=["left", _R])


# ── Diversion emissions ───────────────────────────────────────────────────────

def diversion_emissions_to_typst(controller=None) -> str:
    data = get_traffic_and_road_data()
    em_data = get_diversion_emissions_data()
    mode = em_data.get("mode")

    if mode == "Calculate by Vehicle":
        vehicle_data = data.get("vehicle_data", {})
        factors = em_data.get("emission_factors", {})
        reroute_km = float(data.get("additional_reroute_distance_km", 0.0) or 0)
        rows, total = [], 0.0
        for key, label in _VEHICLES:
            vpd = int(vehicle_data.get(key, {}).get("vehicles_per_day", 0) or 0)
            factor = float(factors.get(key, 0.0) or 0)
            emissions = vpd * factor * reroute_km
            total += emissions
            rows.append([s(label), num(vpd, 0), num(factor), num(emissions)])
        rows.append([strong("Total Daily Emissions"), "[]", "[]", call("strong", num(total))])
        out = simple_table(["Vehicle Type", "Vehicles / Day", "Factor (kg/veh-km)", "Emissions (kg/day)"],
                           rows, f"Traffic Diversion Emissions (Detour: {reroute_km:.2f} km)",
                           "tab:diversion_emissions", aligns=["left", _R, _R, _R])
    elif mode == "Enter Directly":
        direct = em_data.get("direct_entry", {})
        val = float(direct.get("total_direct_emissions", 0.0) or 0)
        source = (direct.get("source") or "").strip()
        comments = (direct.get("comments") or "").strip()
        total_cell = call("strong", s(f"{val:,.{DECIMAL_PLACES}f} kgCO₂e/day"))
        paragraph = rich_paragraph(
            s("The total traffic diversion emissions, entered directly, amount to "), total_cell,
            s("." + (f" This estimate is based on {source}." if source else " Source not mentioned.")
              + (f" {comments}" if comments else "")),
        )
        details = [("Total Daily Diversion Emissions", total_cell),
                   ("Source", s(source or "Not mentioned"))]
        if comments:
            details.append(("Comments", s(comments)))
        out = entered_value_block(paragraph, details)
    else:
        return ""

    remarks = format_remarks_typst(em_data)
    return out + ("\n\n" + remarks if remarks else "")


# ── WPI (Appendix C) ──────────────────────────────────────────────────────────

def _wpi_section(title: str, data: dict, decimals: int) -> list:
    rows = [span(1 + len(_WPI_COLUMNS), strong(title))]
    keys = [_col_key(c) for c in _WPI_COLUMNS]
    for vkey, vlabel in _WPI_VEHICLES:
        vdata = data.get(vkey, {})
        rows += [s(vlabel), *(num(vdata.get(k), decimals) for k in keys)]
    return rows


def wpi_tables_to_typst(controller=None) -> str:
    """WPI ratios, selected-year and base-year values in one table."""
    snapshot = get_traffic_and_road_data().get("wpi", {}).get("data_snapshot", {})
    n = len(_WPI_COLUMNS)
    rows = (_wpi_section("Ratio (Selected / Base)", snapshot.get("ratio", {}), DECIMAL_PLACES_RATIO)
            + _wpi_section("Selected Year Values", snapshot.get("selected", {}), DECIMAL_PLACES)
            + _wpi_section("Base Year Values (2019)", snapshot.get("base", {}), DECIMAL_PLACES))
    header = [strong("Vehicle"), *(strong(c.label) for c in _WPI_COLUMNS)]
    tbl = table(["1.3fr"] + ["1fr"] * n, ["left"] + [_R] * n, header, rows)
    return figure("text(size: 0.7em, " + tbl + ")",
                  "WPI Adjustment Factors (Combined). All values in INR.", "tab:wpi_combined")
