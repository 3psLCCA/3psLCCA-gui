"""Recycling: materials included in the recyclability calculation and those
left out, with the reason."""
from ..gui.components.utils.common_requested_data import get_chunk, get_currency
from .html_to_typst import format_remarks_typst
from .structure_work_data_typst import collect_for_recycling, get_all_structure_chunks, table_sections
from .typst_helpers import EMDASH, num, s


def _included_table(included: dict) -> str:
    currency = get_currency()
    sections = [
        (f"{category} — {comp}", [
            [s(r["name"]), num(r["pct"]), num(r["rec_qty"]), s(r["unit"]),
             num(r["scrap"]), num(r["rec_val"])]
            for r in rows])
        for (category, comp), rows in included.items()
    ]
    return table_sections(
        ["2.2fr", "1fr", "1.1fr", "0.7fr", "1.1fr", "1.2fr"], ["left", "right", "right", "left", "right", "right"],
        "Materials Included in Recyclability Calculation", "tab:recycling_included",
        ["Material", "Recyclability %", "Recyclable Quantity", "Unit",
         f"Scrap Rate ({currency})", f"Recovered Value ({currency})"], sections)


def _excluded_table(excluded: dict) -> str:
    sections = [
        (f"{category} — {comp}", [[s(r["name"]), s(r["reason"] or EMDASH)] for r in rows])
        for (category, comp), rows in excluded.items()
    ]
    return table_sections(["1fr", "1fr"], ["left", "left"],
                          "Materials Excluded from Recyclability Calculation",
                          "tab:recycling_excluded", ["Material", "Reason"], sections)


def recycling_to_typst(controller=None) -> str:
    included, excluded = collect_for_recycling(get_all_structure_chunks())
    parts = [_included_table(included) if included else "",
             _excluded_table(excluded) if excluded else "",
             format_remarks_typst(get_chunk("recycling_data"))]
    return "\n\n".join(p for p in parts if p)
