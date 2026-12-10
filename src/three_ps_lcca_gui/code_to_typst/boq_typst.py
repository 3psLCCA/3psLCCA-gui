"""Bill of Quantities as a Typst PDF: cover, contents, bridge data, one
table per category, the mark legend, and the summary with the grand total."""
from pathlib import Path

from ..gui.components.structure.material_flags import material_flag
from ..gui.components.utils.common_requested_data import get_currency
from ..gui.components.utils.definitions import STRUCTURE_CHUNKS, UNIT_DISPLAY
from ..gui.components.utils.display_format import to_number
from .bridge_data_typst import bridge_data_to_typst
from .structure_work_data_typst import (
    _db_number, fmt, get_all_structure_chunks, legend, mat_cell, report_databases_of,
    table_sections,
)
from .title_page import DISCLAIMER_BOQ, title_page
from .typst_helpers import (
    call, clearpage, compile_pdf, document, figure, front_matter, logo_asset, s, section,
    strong, subsection, table,
)

_WIDTHS = ["auto", "1fr", "auto", "auto", "auto", "auto"]
_ALIGNS = ["left", "left", "left", "right", "right", "right"]


def _total_row(label: str, amount: float) -> list:
    return ["[]", strong(label), "[]", "[]", "[]", call("strong", fmt(amount))]


def _summary_table(totals: list, grand: float, currency: str) -> str:
    """Category totals and the grand total."""
    rows = []
    for n, (name, amount) in enumerate(totals, 1):
        rows += [s(str(n)), s(name), fmt(amount)]
    rows += ["[]", strong("GRAND TOTAL"), call("strong", fmt(grand))]
    header = [strong("Sr. No."), strong("Category"), strong(f"Amount ({currency})")]
    tbl = table(["auto", "1fr", "auto"], ["left", "left", "right"], header, rows)
    return figure(tbl, "Bill of Quantities: Summary", "tab:boq_summary")


def boq_parts(controller=None) -> dict | None:
    """BOQ pieces: one table per category (components with their items,
    subtotals and a category total), the legend, and the summary table.
    Reads only the saved structure data. None if there are no items."""
    currency = get_currency()
    all_chunks = get_all_structure_chunks()
    databases = report_databases_of(all_chunks)
    headers = ["Sr. No.", "Description of Item", "Unit", "Quantity",
               f"Rate ({currency})", f"Amount ({currency})"]

    tables: list = []
    totals: list = []
    cat_no = 0
    n_items = 0
    for chunk_id, category in STRUCTURE_CHUNKS:
        comps = {
            name: [i for i in items if not i.get("state", {}).get("in_trash", False)]
            for name, items in (all_chunks.get(chunk_id) or {}).items()
        }
        comps = {name: items for name, items in comps.items() if items}
        if not comps:
            continue
        cat_no += 1
        sections: list = []
        cat_total = 0.0
        for comp_no, (comp, items) in enumerate(comps.items(), 1):
            rows, sub = [], 0.0
            n_items += len(items)
            for n, item in enumerate(items, 1):
                v = item.get("values", {})
                qty, rate = to_number(v.get("quantity")), to_number(v.get("rate"))
                sub += qty * rate
                rows.append([
                    s(f"{cat_no}.{comp_no}.{n}"),
                    mat_cell(v.get("material_name", ""), material_flag(item),
                             _db_number(item, databases)),
                    s(UNIT_DISPLAY.get(v.get("unit", ""), v.get("unit")) or ""),
                    fmt(qty), fmt(rate), fmt(qty * rate),
                ])
            rows.append(_total_row(f"Subtotal - {comp}", sub))
            cat_total += sub
            sections.append((f"{cat_no}.{comp_no}  {comp}", rows))
        sections[-1][1].append(_total_row(f"Total - {category}", cat_total))
        totals.append((category, cat_total))
        tables.append(table_sections(
            _WIDTHS, _ALIGNS, f"Bill of Quantities: {category}",
            f"tab:boq_{chunk_id}", headers, sections))
    if not tables:
        return None
    grand = sum(t for _, t in totals)
    return {
        "tables": "\n\n".join(tables),
        "legend": legend(currency, databases),
        "summary": _summary_table(totals, grand, currency),
        "grand": grand,
        "currency": currency,
        "n_categories": len(totals),
        "n_items": n_items,
    }


def boq_document(controller=None) -> tuple[str, dict]:
    """Complete Typst source, and {file name: path} of the images it uses."""
    cover, assets = title_page(controller, "Total Initial Construction Cost",
                               disclaimer=DISCLAIMER_BOQ)
    parts = boq_parts(controller)
    body = [
        cover,
        front_matter(figures=False),
        clearpage(),
        section("Input data"),
        subsection("Bridge geometry and description"),
        bridge_data_to_typst(controller),
    ]
    if parts:
        body += [
            clearpage(),
            section("Detailed bill of quantities"),
            parts["tables"],
            parts["legend"],
            subsection("Summary of costs"),
            parts["summary"],
        ]
    return (document("\n\n".join(body), "Bill of Quantities"),
            {**logo_asset(), **assets})


def build_boq_pdf(controller, path: str) -> None:
    """Compile the BOQ to a PDF at *path* (needs no calculated results)."""
    source, assets = boq_document(controller)
    compile_pdf(source, Path(path), assets)
