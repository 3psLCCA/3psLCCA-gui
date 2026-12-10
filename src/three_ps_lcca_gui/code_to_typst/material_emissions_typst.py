"""Material emissions: materials included in the carbon emissions
calculation and those left out, with the reason."""
from ..gui.components.utils.common_requested_data import get_chunk
from .html_to_typst import format_remarks_typst
from .structure_work_data_typst import collect_for_emissions, get_all_structure_chunks, table_sections
from .typst_helpers import EMDASH, num, s


def _ef_unit(unit: str) -> str:
    return (unit or "").replace("CO2e", "CO₂e").replace("m2", "m²").replace("m3", "m³")


def _included_table(included: dict) -> str:
    sections = [
        (f"{category} — {comp}", [
            [s(r["material"]), num(r["qty"]), s(r["unit"]), num(r["cf"]), num(r["ef"]),
             s(_ef_unit(r["ef_unit"])), num(r["total"])]
            for r in rows])
        for (category, comp), rows in included.items()
    ]
    return table_sections(
        ["2.2fr", "1fr", "0.7fr", "1fr", "1fr", "1.2fr", "1.2fr"], ["left", "right", "left", "right", "right", "left", "right"],
        "Materials Included in Carbon Emissions Calculation", "tab:material_emissions_included",
        ["Material", "Quantity", "Unit", "Conversion Factor", "Emission Factor",
         "Emission Factor Unit", "Total (kgCO₂e)"], sections)


def _excluded_table(excluded: dict) -> str:
    sections = [
        (f"{category} — {comp}", [[s(name), s(reason or EMDASH)] for name, reason in entries])
        for (category, comp), entries in excluded.items()
    ]
    return table_sections(["1fr", "1fr"], ["left", "left"],
                          "Materials Excluded from Carbon Emissions Calculation",
                          "tab:material_emissions_excluded", ["Material", "Exclusion Reason"], sections)


def material_emissions_to_typst(controller=None) -> str:
    included, excluded = collect_for_emissions(get_all_structure_chunks())
    parts = [_included_table(included) if included else "",
             _excluded_table(excluded) if excluded else "",
             format_remarks_typst(get_chunk("material_emissions_data"))]
    return "\n\n".join(p for p in parts if p)
