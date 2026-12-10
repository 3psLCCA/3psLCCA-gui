"""On-site emissions from machinery and equipment: detailed per equipment,
or entered as a lump sum (electricity and fuel)."""
from ..gui.components.utils.common_requested_data import get_machinery_emissions_data
from .html_to_typst import format_remarks_typst
from .typst_helpers import DECIMAL_PLACES, call, num, rich_paragraph, s, simple_table, to_float

_R = "right"


def _detailed(data: dict) -> str:
    rows = []
    for row in data.get("detailed", {}).get("rows", []):
        rate, hrs, days, ef = (to_float(row.get(k, 0)) for k in ("rate", "hrs", "days", "ef"))
        consumption = (rate or 0) * (hrs or 0) * (days or 0)
        rows.append([s(row.get("name", "")), s(row.get("source", "")), num(rate), num(hrs),
                     num(days), num(ef), num(consumption), num(consumption * (ef or 0))])
    if not rows:
        return ""
    return simple_table(
        ["Equipment Name", "Energy Source", "Fuel / Power Rating", "Avg Hrs / Day",
         "No. of Days", "Emission Factor (kgCO₂e/unit)", "Consumption", "Emissions (kgCO₂e)"],
        rows, "Machinery and Equipment Emissions (Detailed)", "tab:machinery_equipment_emissions",
        aligns=["left", "left"] + [_R] * 6)


def _lumpsum(data: dict) -> str:
    ls = data.get("lumpsum", {})
    rows, total = [], 0.0
    for label, cons_key, days_key, ef_key in [
        ("Electricity", "elec_consumption_per_day", "elec_days", "elec_ef"),
        ("Fuel",        "fuel_consumption_per_day", "fuel_days", "fuel_ef"),
    ]:
        cons, days, ef = (to_float(ls.get(k, 0)) for k in (cons_key, days_key, ef_key))
        emission = (cons or 0) * (days or 0) * (ef or 0)
        total += emission
        rows.append([s(label), num(cons), num(days), num(ef), num(emission)])
    paragraph = rich_paragraph(
        s("Machinery and equipment emissions have been entered as a lump sum. "
          "The total on-site carbon emissions amount to "),
        call("strong", s(f"{total:,.{DECIMAL_PLACES}f} kgCO₂e")),
        s(", comprising contributions from electricity consumption and fuel usage as detailed below."),
    )
    tbl = simple_table(["Source", "Consumption / Day", "Days", "Emission Factor (kgCO₂e/unit)",
                        "Emissions (kgCO₂e)"], rows,
                       "Machinery and Equipment Emissions (Lump Sum)",
                       "tab:lumpsum_machinery_equipment_emissions", aligns=["left"] + [_R] * 4)
    return paragraph + "\n\n" + tbl


def machinery_emissions_to_typst(controller=None) -> str:
    data = get_machinery_emissions_data()
    out = _lumpsum(data) if data.get("mode", "detailed") == "lumpsum" else _detailed(data)
    remarks = format_remarks_typst(data)
    return "\n\n".join(p for p in (out, remarks) if p)
