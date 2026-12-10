"""Structure work data: gathering the structure items once for every report
(BOQ, construction data, material emissions, recycling), the material cell
with its source mark, the mark legend, and the construction-data tables."""
from collections import defaultdict

from ..gui.components.structure.material_flags import (
    db_label, material_db_key, material_flag, report_databases,
)
from ..gui.components.utils.common_requested_data import get_chunk, get_currency
from ..gui.components.utils.definitions import STRUCTURE_CHUNKS, UNIT_DISPLAY
from .typst_helpers import (
    DECIMAL_PLACES, EMDASH, THIN_SPACE, call, centered, figure, s, seq, span, strong, table,
    to_float,
)


# ── Gathering the data ────────────────────────────────────────────────────────

def get_all_structure_chunks() -> dict:
    """Fetch all four structure chunks once; returns {chunk_id: data_dict}."""
    return {chunk_id: get_chunk(chunk_id) for chunk_id, _ in STRUCTURE_CHUNKS}


def report_databases_of(all_chunks: dict) -> list:
    """Databases used in the structure data, in the order the reports list
    the materials (category, component, item): the same numbers in every report."""
    items = [item
             for chunk_id, _ in STRUCTURE_CHUNKS
             for comp_items in (all_chunks.get(chunk_id) or {}).values()
             for item in (comp_items or [])]
    return report_databases(items)


def _db_number(item: dict, databases: list) -> int | None:
    """The item's database number, or None (one database, Excel or manual)."""
    key = material_db_key(item)
    return databases.index(key) + 1 if len(databases) > 1 and key in databases else None


def _live_items(all_chunks: dict):
    """(category, component, item) for every item not in the trash."""
    for chunk_id, category in STRUCTURE_CHUNKS:
        for comp_name, items in (all_chunks.get(chunk_id) or {}).items():
            for item in items or []:
                if not item.get("state", {}).get("in_trash", False):
                    yield category, comp_name, item


def collect_for_emissions(all_chunks: dict) -> tuple[defaultdict, defaultdict]:
    """Split structure items into (included, excluded) for material-emissions tables.

    Returns two defaultdict(list) keyed by (category, comp_name).
      included values: dicts with material/qty/unit/cf/ef/ef_unit/total keys
      excluded values: (material_name, reason) tuples
    """
    included = defaultdict(list)
    excluded = defaultdict(list)
    for category, comp_name, item in _live_items(all_chunks):
        values = item.get("values", {})
        key = (category, comp_name)
        qty = float(values.get("quantity", 0) or 0)
        cf = float(values.get("conversion_factor", 1) or 1)
        ef = float(values.get("carbon_emission", 0) or 0)
        if item.get("state", {}).get("included_in_carbon_emission") is True:
            included[key].append({
                "material": values.get("material_name", ""),
                "qty": qty, "unit": UNIT_DISPLAY.get(values.get("unit", ""), values.get("unit", "")),
                "cf": cf, "ef": ef, "ef_unit": values.get("carbon_unit", ""),
                "total": qty * cf * ef,
            })
        else:
            reason = (values.get("exclusion_reason") or {}).get("carbon", "") or "Incomplete Data"
            excluded[key].append((values.get("material_name", ""), reason))
    return included, excluded


def collect_for_recycling(all_chunks: dict) -> tuple[defaultdict, defaultdict]:
    """Split structure items into (included, excluded) for recycling tables.

    Returns two defaultdict(list) keyed by (category, comp_name).
      included values: dicts with name/qty/unit/pct/rec_qty/scrap/rec_val keys
      excluded values: dicts with name/qty/unit/pct/scrap/reason keys
    """
    included = defaultdict(list)
    excluded = defaultdict(list)
    for category, comp_name, item in _live_items(all_chunks):
        values = item.get("values", {})
        key = (category, comp_name)
        qty = float(values.get("quantity", 0) or 0)
        pct = float(values.get("post_demolition_recovery_percentage")
                    or values.get("recyclability_percentage") or 0)
        scrap = float(values.get("scrap_rate", 0) or 0)
        unit = UNIT_DISPLAY.get(values.get("unit", ""), values.get("unit", ""))
        name = values.get("material_name", "")
        valid = pct > 0 and scrap > 0 and qty > 0
        if valid and item.get("state", {}).get("included_in_recyclability", True):
            rec_qty = qty * (pct / 100)
            included[key].append({
                "name": name, "qty": qty, "unit": unit, "pct": pct,
                "rec_qty": rec_qty, "scrap": scrap, "rec_val": rec_qty * scrap,
            })
        else:
            excluded[key].append({
                "name": name, "qty": qty, "unit": unit, "pct": pct, "scrap": scrap,
                "reason": "Incomplete Data" if not valid else "Manually Excluded",
            })
    return included, excluded


# ── Table pieces ──────────────────────────────────────────────────────────────

# report mark per material_flag() result, set as a superscript after the name
# together with the database number (see material_flags.report_databases)
SOURCE_MARK = {
    "db":                 "",
    "manual":             "#",
    "db_modified":        "§",  # §
    "excel":              "†",  # †
    "excel_modified":     "‡",  # ‡
    "custom_db":          "¶",  # ¶
    "custom_db_modified": "‖",  # ‖
}

_LEGEND = [
    ("manual", "Manually entered"),
    ("db_modified", "Modified from database"),
    ("excel", "Imported from Excel"),
    ("excel_modified", "Imported from Excel and modified"),
    ("custom_db", "From custom database"),
    ("custom_db_modified", "Modified from custom database"),
]

_CENTER_DASH = centered(s(EMDASH))


def fmt(val) -> str:
    """Amount with thousands separators, or a centred dash when missing."""
    val = to_float(val)
    if val is None:
        return _CENTER_DASH
    return s(f"{val:,.{DECIMAL_PLACES}f}")


def mat_cell(name: str, source: str, number: int | None = None) -> str:
    """Material name with its mark and, if given, its database number."""
    if not name:
        return _CENTER_DASH
    sup = THIN_SPACE.join(x for x in (SOURCE_MARK.get(source, ""), str(number or "")) if x)
    return seq(s(name), call("super", s(sup))) if sup else s(name)


def legend(currency: str, databases: list = ()) -> str:
    """Mark legend; with databases, also names them: numbered when two or
    more, otherwise the one database."""
    gap = "h(1em)"
    parts = [s(f"All rates and totals in {currency}."), gap,
             s(EMDASH), "h(0.17em)", s("Database value (default);")]
    for n, (key, text) in enumerate(_LEGEND):
        end = ";" if n < len(_LEGEND) - 1 else ""
        parts += [gap, call("super", s(SOURCE_MARK[key])), "h(0.17em)", s(text + end)]
    lines = ["#" + call("par", seq(*parts))]
    if len(databases) == 1:
        lines.append("#" + call("par", s("Database: " + db_label(databases[0]))))
    elif databases:
        dbs = [s("Databases: ")]
        for n, key in enumerate(databases, 1):
            if n > 1:
                dbs += [s(";"), gap]
            dbs += [call("super", s(str(n))), "h(0.17em)", s(db_label(key))]
        lines.append("#" + call("par", seq(*dbs)))
    return "\n".join(lines)


def table_sections(widths: list, aligns: list, caption: str, label: str,
                   headers: list, sections: list) -> str:
    """Table of component sections, each a bold title row then its rows.

    sections: list of (title, [[cell, ...], ...]); cells are Typst code.
    """
    n_cols = len(widths)
    rows: list[str] = []
    for title, section_rows in sections:
        if not section_rows:
            continue
        rows.append(span(n_cols, strong(title)))
        for row in section_rows:
            rows += row
    return figure(table(widths, aligns, [strong(h) for h in headers], rows), caption, label)


# ── Construction data (structure work tables) ─────────────────────────────────

_CAPTIONS = {
    "str_foundation":      "Structure Work Data: Foundation",
    "str_sub_structure":   "Structure Work Data: Sub-Structure",
    "str_super_structure": "Structure Work Data: Super Structure",
    "str_misc":            "Structure Work Data: Miscellaneous",
}


def _structure_table(chunk_id: str, chunk: dict, currency: str, databases: list) -> str:
    headers = ["Material", "Quantity", "Unit", "Rate/Unit", "Rate Source", f"Total ({currency})"]
    sections = []
    for component_name, items in (chunk or {}).items():
        rows = []
        for item in items or []:
            if item.get("state", {}).get("in_trash"):
                continue
            v = item.get("values", {})
            qty, rate = to_float(v.get("quantity")), to_float(v.get("rate"))
            total = qty * rate if qty is not None and rate is not None else None
            rows.append([
                mat_cell(v.get("material_name", ""), material_flag(item), _db_number(item, databases)),
                fmt(qty),
                s(UNIT_DISPLAY.get(v.get("unit", ""), v.get("unit")) or EMDASH),
                fmt(rate),
                s(v.get("rate_source") or EMDASH),
                fmt(total),
            ])
        sections.append((component_name, rows))
    return table_sections(["1fr", "auto", "auto", "auto", "auto", "auto"],
                          ["left", "right", "left", "right", "left", "right"],
                          _CAPTIONS[chunk_id], f"tab:{chunk_id}", headers, sections)


def structure_work_data_to_typst(controller=None) -> str:
    """One table per structure category, then the mark legend."""
    currency = get_currency()
    all_chunks = get_all_structure_chunks()
    databases = report_databases_of(all_chunks)
    tables = [_structure_table(chunk_id, all_chunks.get(chunk_id), currency, databases)
              for chunk_id, _ in STRUCTURE_CHUNKS]
    return "\n\n".join(tables + [legend(currency, databases)])
