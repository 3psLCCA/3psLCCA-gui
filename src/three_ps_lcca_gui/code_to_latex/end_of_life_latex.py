from pylatex import NoEscape
from pylatex.utils import escape_latex

from ..gui.components.utils.common_requested_data import get_chunk, get_currency
from .SETTINGS import DECIMAL_PLACES_FOR_LATEX
from .html_to_latex import format_remarks_latex
from .structure_work_data_latex import (
    get_all_structure_chunks,
    collect_for_end_of_life,
    longtable_sections,
)
from .common_code import latex_layout

_EMDASH = r"\textemdash"

_INC_COLS = 6
_INC_SPEC = latex_layout("end_of_life_included")

_EXC_COLS    = 1
_EXC_SPEC    = latex_layout("end_of_life_excluded")
_EXC_HEADERS = ["Material"]


def _fmt(val) -> str:
    try:
        return f"{float(val):,.{DECIMAL_PLACES_FOR_LATEX}f}"
    except (TypeError, ValueError):
        return _EMDASH


def _get_included_table(included: dict, controller) -> str:
    if not included:
        return ""

    currency = escape_latex(get_currency(controller))
    headers = [
        "Material",
        NoEscape(r"Recyclability \%"),
        "Recyclable Quantity",
        "Unit",
        f"Scrap Rate ({currency})",
        f"Recovered Value ({currency})",
    ]

    sections = []
    for (category, comp_name), rows in included.items():
        cells = [
            [
                escape_latex(r["name"]),
                _fmt(r["pct"]),
                _fmt(r["rec_qty"]),
                escape_latex(r["unit"]),
                _fmt(r["scrap"]),
                _fmt(r["rec_val"]),
            ]
            for r in rows
        ]
        sections.append((f"{category} — {comp_name}", cells))

    return longtable_sections(
        _INC_SPEC, _INC_COLS,
        "Materials Included in Recyclability Calculation",
        "tab:end_of_life_included",
        headers, sections,
    )


def _get_excluded_table(excluded: dict) -> str:
    if not excluded:
        return ""

    sections = []
    for (category, comp_name), rows in excluded.items():
        cells = [
            [escape_latex(r["name"])]
            for r in rows
        ]
        sections.append((f"{category} — {comp_name}", cells))

    return longtable_sections(
        _EXC_SPEC, _EXC_COLS,
        "Materials Excluded from Recyclability Calculation",
        "tab:end_of_life_excluded",
        _EXC_HEADERS, sections,
    )


def end_of_life_to_latex(controller) -> str:
    all_chunks = get_all_structure_chunks(controller)
    included, excluded = collect_for_end_of_life(all_chunks)

    parts = [_get_included_table(included, controller), _get_excluded_table(excluded)]
    out = "\n\n".join(t for t in parts if t)

    data = get_chunk(controller, "end_of_life_data")
    remarks = format_remarks_latex(data)
    if remarks:
        out += "\n\n" + remarks
    return out
