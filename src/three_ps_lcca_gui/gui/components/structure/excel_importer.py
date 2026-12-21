"""
excel_importer.py
=================
Excel → Material import pipeline.

Flow:
  1. User picks an .xlsx file via ExcelImportDialog
  2. Parser reads every sheet (sheet name = structural category)
  3. Schema verifier checks columns and flags row-level errors
  4. ImportPreviewWindow opens - one tab per sheet
     - Invalid cells highlighted red
     - "Issues" column summarises problems per row
     - User can edit cells inline before confirming
  5. On confirm → validated dicts printed to console
       (replace the print() call with your controller / engine write)

Column format  (CID# prefix)
----------------------------
Every recognised column must be prefixed with "CID#" (case-insensitive).
The part after "cid#" must match the canonical field name EXACTLY.

  Valid  : CID#Name, cid#name, CID#NAME, Cid#Rate
  Invalid: CID#Mat_Name, CID#material_name, Name, rate

Canonical field names
  Required : ID, Name, Quantity, Unit, Rate, Component
  Optional : Rate_Src, Carbon_Emission_Factor,
             Carbon_Emission_units_den (the 'per' unit only, e.g. kg) or
             Carbon_Emission_units (the full unit, e.g. kgCO2e/kg),
             Conversion_Factor, Carbon_Emission_Src,
             Reuse_Pct, Reuse_Rate, Scrap_Pct, Scrap_Rate,
             Dumping_Rate, Grade, Type

Sheet → chunk routing
---------------------
Sheet names are matched (case-insensitive) against SHEET_TO_CHUNK.
Unrecognised sheet names are routed to str_misc and the sheet name is used
as the component name (auto-created if it doesn't exist yet).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from PySide6.QtCore import Qt, QEvent, QRect, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QBrush, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWidgets import QButtonGroup, QRadioButton, QGroupBox
from three_ps_lcca_gui.gui.themes import get_token
from three_ps_lcca_gui.gui.theme import SP1, SP2, SP3, SP4
from .widgets.material_dialog import (
    EOL_ROUTES, _EXCEL_EOL_KEYS, MaterialDialog, build_excel_snapshot, check_material, _field_text, _num,
    name_key,
)
import sys
from ..utils.unit_resolver import (
    get_unit_info as _gui,
    get_known_units as _gku,
)
from ..utils.unit_resolver import get_known_units as _gku
from ..utils.unit_resolver import (
    get_unit_info, has_co2_label, split_carbon_unit, suggest_cf, answer_for_cf,
    carbon_cf, eol_fields,
)
from ..utils.table_widgets import TableCard, fit_to_contents
from three_ps_lcca_gui.gui.assets.themes.column_style import apply_column_style
from PySide6.QtWidgets import QPlainTextEdit
import traceback
import json
import re
import textwrap
import datetime as _dt

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Canonical field names recognised after the "CID#" prefix.
# The prefix match is case-insensitive; the field name must match EXACTLY.
# e.g.  "CID#Name" → "Name", "cid#rate" → "Rate"  ✓
#        "CID#material_name"                         ✗  (not in this set)
CID_PREFIX = "cid#"

CID_FIELDS: set[str] = {
    "ID",
    "Name",
    "Quantity",
    "Unit",
    "Rate",
    "Rate_Src",
    "Carbon_Emission_Factor",
    "Carbon_Emission_units",
    "Carbon_Emission_units_den",
    "Conversion_Factor",
    "Carbon_Emission_Src",
    "Reuse_Pct",
    "Reuse_Rate",
    "Scrap_Pct",
    "Scrap_Rate",
    "Dumping_Rate",
    "Component",
}

# All keys are lowercase - lookup uses field_part.lower() for case-insensitive matching.
# Required columns: name, unit, rate.  All others (including id) are optional.
CID_TO_INTERNAL: dict[str, str] = {
    "id": "src_id",  # optional — Excel column CID#ID maps to internal src_id
    "name": "name",
    "quantity": "quantity",
    "unit": "unit",
    "rate": "rate",
    "rate_src": "rate_src",
    "carbon_emission_factor": "carbon_emission",
    "carbon_emission_units": "carbon_emission_units",  # full unit, see _full_carbon_unit
    "carbon_emission_units_den": "carbon_emission_units_den",
    "conversion_factor": "conversion_factor",
    "carbon_emission_src": "carbon_emission_src",
    "reuse_pct": "reuse_pct",
    "reuse_rate": "reuse_rate",
    "scrap_pct": "scrap_pct",
    "scrap_rate": "scrap_rate",
    "dumping_rate": "dumping_rate",
    "component": "component",
}


UNCATEGORISED = "Uncategorised"

NUMERIC_FIELDS = {
    "rate",
    "carbon_emission",
    "conversion_factor",
    *_EXCEL_EOL_KEYS,
    "quantity",
}

# Sheet name (lowercase) → engine chunk key.
# Unrecognised sheets fall back to str_misc with the sheet name as component.
SHEET_TO_CHUNK: dict[str, str] = {
    "foundation": "str_foundation",
    "sub-structure": "str_sub_structure",
    "substructure": "str_sub_structure",
    "super-structure": "str_super_structure",
    "superstructure": "str_super_structure",
    "misc": "str_misc",
    "miscellaneous": "str_misc",
}

FALLBACK_CHUNK = "str_misc"


# No OK_COLOR - default background is left untouched (inherits theme)

def _is_warning(record: dict) -> bool:
    """A row painted as a warning: no errors, and a warning or a name that
    already exists in the project (same test the table uses to tint it)."""
    if record.get("_errors"):
        return False
    return bool(record.get("_warnings")) or bool(record.get("_duplicate_name"))


# ---------------------------------------------------------------------------
# Step 1 - Raw parse
# ---------------------------------------------------------------------------


def _normalise_header(h: str) -> str:
    return str(h).strip().lower()


def _parse_cid_header(raw: str) -> str | None:
    """
    Return the internal key if raw header is a valid CID# column, else None.
    Entire header is lowercased before matching - case-insensitive throughout.
    e.g. "CID#Name" → "name",  "cid#rate" → "rate",  "Name" → None
    """
    stripped = str(raw).strip().lower()
    if not stripped.startswith(CID_PREFIX):
        return None
    field_part = stripped[len(CID_PREFIX) :]
    return CID_TO_INTERNAL.get(field_part)


def _build_column_map(
    headers: list[str],
) -> tuple[dict[str, int], list[str], list[str]]:
    """
    Return ({internal_key: col_index}, [unrecognised_cid_headers], [duplicate_cid_headers]).
    - Unrecognised: CID# prefix present but field name wrong.
    - Duplicate: valid CID# field seen more than once (first occurrence wins).
    """
    col_map: dict[str, int] = {}
    unrecognised: list[str] = []
    duplicates: list[str] = []
    for col_idx, raw in enumerate(headers):
        internal = _parse_cid_header(raw)
        if internal is not None:
            if internal not in col_map:
                col_map[internal] = col_idx
            else:
                duplicates.append(str(raw).strip())
        elif str(raw).strip().lower().startswith(CID_PREFIX):
            unrecognised.append(str(raw).strip())
    return col_map, unrecognised, duplicates


def parse_excel(path: str) -> dict:
    """
    Read all sheets.  Returns:
        {
            "materials": { sheet_name: [ {raw_fields…, _row_num, _errors: [], _warnings: []} ] },
            "metadata":  [ {"key": ..., "value": ...}, ... ]   # empty if no Metadata sheet
        }
    Only CAT# sheets are processed as material sheets; all others are skipped.
    A sheet named "Metadata" (case-insensitive) is parsed separately into the metadata list.
    """
    try:
        all_sheets: dict[str, pd.DataFrame] = pd.read_excel(
            path, sheet_name=None, header=None, dtype=str
        )
    except PermissionError:
        raise ValueError(
            "Could not open the file - it may be open in Excel or another application. "
            "Close it and try again."
        )
    except Exception as exc:
        raise ValueError(f"Could not open file: {exc}") from exc

    materials: dict[str, list[dict]] = {}
    metadata: list[dict] = []
    not_kg: list[str] = []  # tCO2 / gCO2 carbon units: the file is refused

    for sheet_name, df in all_sheets.items():
        if df.empty:
            continue

        # Metadata sheet - parse separately, never as materials
        if sheet_name.strip().lower() == "metadata":
            metadata = _parse_metadata_sheet(df)
            continue

        # Only process CAT# sheets as material sheets
        if not sheet_name.strip().lower().startswith("cat#"):
            continue

        # Find header row - first row that contains at least one CID# column
        header_row_idx = _find_header_row(df)
        if header_row_idx is None:
            continue

        headers = [str(c) for c in df.iloc[header_row_idx].tolist()]
        col_map, unrecognised_hdrs, duplicate_hdrs = _build_column_map(headers)
        data_rows = df.iloc[header_row_idx + 1 :].reset_index(drop=True)

        # EC2: header-only sheet - add a placeholder so the tab still appears
        if data_rows.empty or data_rows.shape[0] == 0:
            materials[sheet_name] = []
            continue

        # Build per-sheet warnings that apply to every row
        sheet_warns: list[str] = []
        if unrecognised_hdrs:
            sheet_warns.append(
                f"Unrecognised CID# column(s) ignored: {', '.join(unrecognised_hdrs)}"
            )
        if duplicate_hdrs:
            sheet_warns.append(
                f"Duplicate CID# column(s) - first occurrence used: {', '.join(duplicate_hdrs)}"
            )

        rows: list[dict] = []
        for i, row in data_rows.iterrows():
            raw_values = row.tolist()

            # Skip completely blank rows
            if all((v is None or str(v).strip() in ("", "nan")) for v in raw_values):
                continue

            row_warns = list(sheet_warns)  # copy so each row has its own list

            record: dict[str, Any] = {
                "_row_num": header_row_idx + 2 + i,  # 1-based Excel row
                "_errors": [],
                "_warnings": row_warns,
            }
            for field, col_idx in col_map.items():
                raw = raw_values[col_idx] if col_idx < len(raw_values) else None
                val = _clean_value(raw)
                # EC4: flag formula strings in numeric fields
                if val.startswith("=") and field in NUMERIC_FIELDS:
                    record["_warnings"].append(
                        f"'{field}' contains a formula '{val}' - replace with a plain number"
                    )
                    val = ""
                record[field] = val
            bad = _full_carbon_unit(record)
            if bad:
                not_kg.append(f"{sheet_name} row {record['_row_num']}: '{bad}'")

            # the row as the file had it, untouched by validation or edits;
            # record_to_material_dict compares against it on import
            record["_original"] = {f: v for f, v in record.items() if not f.startswith("_")}
            rows.append(record)

        materials[sheet_name] = rows

    if not_kg:
        raise ValueError(
            "File not imported: carbon units must be in kgCO2e (e.g. kgCO2e/kg), "
            "not another mass such as tCO2e or gCO2e. Fix these and import again:\n"
            + "\n".join(not_kg[:20])
            + (f"\n…and {len(not_kg) - 20} more" if len(not_kg) > 20 else ""))
    return {"materials": materials, "metadata": metadata}


def _full_carbon_unit(record: dict) -> str | None:
    """Turn a CID#Carbon_Emission_units cell (the full unit, 'kgCO₂e/<per
    unit>') into the 'per' unit, as if the file had CID#Carbon_Emission_units_den.
    Only kgCO₂ (₂ or 2, 'e' optional, any case) is taken: another mass (tCO2,
    gCO2) is returned, and parse_excel refuses the whole file for it. Any
    other cell is a row error; when it puts a unit on the CO₂ side
    (kgCO2-mm/m), the error says how to write it (kgCO2/m/mm)."""
    full = record.pop("carbon_emission_units", "")
    if not full:
        return
    errs = record["_errors"]
    parts = split_carbon_unit(full)
    if parts is None:
        hint = ""
        num, sep, den = full.partition("/")
        co2, dash, extra = num.strip().replace(" ", "-").partition("-")
        mass = (split_carbon_unit(f"{co2}/x") or (None,))[0]
        if mass not in (None, 1.0):
            return full  # gCO2-mm/m: not kg either
        if sep and dash and "/" not in den and mass == 1.0:
            hint = f" - write it as '{co2}/{den.strip()}/{extra}'"
        elif not has_co2_label(full) and get_unit_info(full)[0] is not None:
            hint = f" - or put only '{full}' in CID#Carbon_Emission_units_den"
        errs.append(f"Carbon unit '{full}' must be kgCO2e/<per unit>, "
                    f"e.g. kgCO2e/kg{hint}")
        return
    kg, den = parts
    if kg != 1.0:
        return full
    given = record.get("carbon_emission_units_den", "")
    if given and given != den:
        errs.append(f"Carbon units '{full}' and '{given}' disagree - fill only one")
        return
    record["carbon_emission_units_den"] = den


def _find_header_row(df: pd.DataFrame) -> int | None:
    """
    Return index of first row that contains at least one valid CID# column.
    Note: pandas reads merged cells as value-in-first-cell, NaN elsewhere,
    so a merged CID#Name header is still detected correctly on the first cell.
    """
    for row_idx in range(min(20, len(df))):
        row_vals = [str(v).strip() for v in df.iloc[row_idx].tolist()]
        if any(_parse_cid_header(v) is not None for v in row_vals):
            return row_idx
    return None


def _clean_value(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw).strip()
    return "" if s.lower() == "nan" else s


def _parse_metadata_sheet(df: pd.DataFrame) -> list[dict]:
    """Parse a Metadata sheet (CID#Keys / CID#Values columns) into a list of dicts."""
    key_col = val_col = header_row = None
    for row_idx in range(min(10, len(df))):
        row = [str(v).strip() for v in df.iloc[row_idx].tolist()]
        for col_idx, cell in enumerate(row):
            if cell.lower() == "cid#keys":
                key_col = col_idx
            elif cell.lower() == "cid#values":
                val_col = col_idx
        if key_col is not None and val_col is not None:
            header_row = row_idx
            break
    if header_row is None:
        return []
    result = []
    for i in range(header_row + 1, len(df)):
        row_vals = df.iloc[i].tolist()
        key = _clean_value(row_vals[key_col] if key_col < len(row_vals) else None)
        val = _clean_value(row_vals[val_col] if val_col < len(row_vals) else None)
        if key:
            result.append({"key": key, "value": val})
    return result


# ---------------------------------------------------------------------------
# Step 2 - Schema verification
# ---------------------------------------------------------------------------


def verify_schema(parsed: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """
    Validate every row in-place.  Appends to _errors / _warnings lists.
    Also stamps _chunk_key and _is_fallback_chunk on each record.
    Returns the same dict (mutated).
    """
    # EC13: track IDs globally across all sheets to catch duplicates
    seen_ids: dict[str, str] = {}  # id_value → "SheetName:row"

    # EC5: track chunk→component combos to detect cross-sheet collisions
    seen_chunk_comps: dict[tuple[str, str], str] = {}  # (chunk, comp) → sheet_name

    for sheet_name, rows in parsed.items():
        # Strip CAT# prefix before routing so "CAT#Foundation" → "foundation"
        _bare = sheet_name.strip()
        if _bare.lower().startswith("cat#"):
            _bare = _bare[4:].strip()
        chunk_key = SHEET_TO_CHUNK.get(_bare.lower(), FALLBACK_CHUNK)
        is_fallback = (
            chunk_key == FALLBACK_CHUNK
            and _bare.lower() not in SHEET_TO_CHUNK
        )

        for record in rows:
            errs: list[str] = record.setdefault("_errors", [])
            warns: list[str] = record.setdefault("_warnings", [])

            # Stamp routing info onto every record
            record["_chunk_key"] = chunk_key
            record["_is_fallback_chunk"] = is_fallback

            # EC6: whitespace-only component → normalise to empty
            comp_val = record.get("component", "")
            if comp_val != comp_val.strip():
                record["component"] = comp_val.strip()

            # For unrecognised CAT# sheets routed to str_misc, prefix component with
            # the bare suffix: "ABC - Expansion Joint"
            if is_fallback:
                comp = record.get("component", "").strip()
                prefix = f"{_bare} - "
                if not comp:
                    record["component"] = UNCATEGORISED
                elif not comp.startswith(prefix):
                    record["component"] = f"{prefix}{comp}"
            elif not record.get("component", "").strip():
                # Recognised sheet with blank component → Uncategorised
                record["component"] = UNCATEGORISED

            # Numeric type check
            for field in NUMERIC_FIELDS:
                val = record.get(field, "")
                if val:
                    try:
                        float(val)
                    except ValueError:
                        errs.append(f"'{field}' must be a number (got '{val}')")

            # Unit validation - use get_unit_info which covers canonical,
            # aliases (rmt→rm, t→tonne etc.) and custom units from DB
            unit = record.get("unit", "").strip()
            if unit:
                try:

                    _si, _ = _gui(unit)
                    if _si is None:
                        warns.append(
                            f"Unknown unit '{unit}' - not in standard list or "
                            f"custom units. Verify before importing."
                        )
                except Exception:
                    # unit_resolver not available (standalone mode) - derive from definitions
                    try:

                        _known = _gku()
                    except Exception:
                        _known = set()
                    if _known and unit.lower() not in _known:
                        warns.append(f"Unknown unit '{unit}' - verify before importing")

            # the Add Material rules, exactly: what it refuses is an error,
            # what it asks to continue with is a warning
            ef_str = record.get("carbon_emission", "")
            den = record.get("carbon_emission_units_den", "")
            # the top unit is always kgCO₂e, so the cell is only the "per" unit
            # (kg): "tCO2e/kg" is saved as "kgCO₂e/tCO2e/kg"; a warning that
            # shows this, so the user can still import it
            if has_co2_label(den):
                warns.append(
                    f"Carbon unit saved as 'kgCO₂e/{den.strip()}'"
                )
            # units of one kind (t and kg) convert by themselves, as in the
            # dialog: the file's factor for them is not saved, so say when it differs
            auto = suggest_cf(record.get("unit", ""), den) if den else None
            file_cf = _num(record.get("conversion_factor"))
            if auto is not None and file_cf is not None and abs(file_cf - auto) > 1e-6 * auto:
                warns.append(f"Conversion factor {file_cf:g} is not used - "
                             f"{record.get('unit', '')} to {den} is always {auto:g}")
            # a value that is not a number is already an error; checking it
            # again here would only repeat it ("must be greater than zero")
            problems = [] if any("must be a number" in e for e in errs) else check_material(
                name=record.get("name", ""),
                unit=record.get("unit", ""),
                quantity=record.get("quantity", ""),
                rate=record.get("rate", ""),
                carbon_on=bool(ef_str or den),
                carbon_den=den,
                emission=ef_str,
                conversion=auto if auto is not None else record.get("conversion_factor", ""),
                eol_on=any(record.get(k, "") for k in _EXCEL_EOL_KEYS),
                **{k: record.get(k, "") for k in _EXCEL_EOL_KEYS},
            )
            for level, _title, message, incomplete in problems:
                if incomplete:
                    section = "carbon" if incomplete == "carbon" else "end-of-life"
                    message = f"{message[:-1]} - {section} is imported excluded."
                (errs if level == "error" else warns).append(message)

            # EC13: duplicate CID#ID across all sheets
            id_val = record.get("src_id", "").strip()
            if id_val:
                loc = f"{sheet_name}:row {record.get('_row_num', '?')}"
                if id_val in seen_ids:
                    warns.append(
                        f"CID#ID '{id_val}' already seen at {seen_ids[id_val]} - may cause conflicts"
                    )
                else:
                    seen_ids[id_val] = loc

            # EC5: cross-sheet chunk+component collision
            comp = record.get("component", "").strip()
            if comp:
                key = (chunk_key, comp)
                if key in seen_chunk_comps and seen_chunk_comps[key] != sheet_name:
                    warns.append(
                        f"Component '{comp}' also appears in sheet "
                        f"'{seen_chunk_comps[key]}' under the same chunk - "
                        f"rows will be merged on import"
                    )
                else:
                    seen_chunk_comps[key] = sheet_name

    return parsed


# ---------------------------------------------------------------------------
# Step 3 - Convert to final dict format
# ---------------------------------------------------------------------------


def _carbon(values: dict) -> dict:
    """The nested carbon_emissions group of material values; {} when there is none."""
    return values.get("carbon_emissions") or {}


def _record_values(record: dict) -> dict:
    """A record's cells as the material values MaterialDialog.get_values() gives."""

    def _float_or_none(key: str):
        return _num(record.get(key))

    raw_unit = record.get("unit", "").strip()
    carbon_ef = _float_or_none("carbon_emission")
    carbon_denom = record.get("carbon_emission_units_den", "").strip()
    eol = {k: _float_or_none(k) for k in _EXCEL_EOL_KEYS}

    unit_to_si, _ = get_unit_info(raw_unit)
    if unit_to_si is None:
        unit_to_si = 1.0

    # the file's carbon factor as the material's answer for its kind of unit
    # (None when blank, or the units convert by themselves)
    ans = answer_for_cf(raw_unit, carbon_denom, _float_or_none("conversion_factor")) \
        if raw_unit and carbon_denom else None

    return {
        "src_id": record.get("src_id", "").strip() or None,
        "material_name": record.get("name", "").strip(),
        "quantity": _float_or_none("quantity"),
        "unit": raw_unit,
        "unit_to_si": unit_to_si,
        "rate": _float_or_none("rate"),
        "rate_source": record.get("rate_src", "").strip() or None,
        # flat file columns -> nested carbon_emissions group (None when the row has no carbon)
        "carbon_emissions": {
            "value": carbon_ef,
            "unit": carbon_denom or None,
            "src": record.get("carbon_emission_src", "").strip() or None,
        } if (carbon_ef is not None or carbon_denom) else None,
        # conversion factors, as MaterialDialog.get_values() saves them
        "cf": {raw_unit: {ans[0]: ans[1]}} if ans and ans[1] is not None else None,
        # the End-of-life columns -> nested end_of_life group, rates per the
        # material unit; None when every rate is 0 or blank (the dialog leaves it out then)
        "end_of_life": {
            "reuse": {"percentage": eol["reuse_pct"], "rate": eol["reuse_rate"], "unit": raw_unit},
            "scrap": {"percentage": eol["scrap_pct"], "rate": eol["scrap_rate"], "unit": raw_unit},
            "dumping": {"rate": eol["dumping_rate"], "unit": raw_unit},
        } if _eol_counts(eol) else None,
    }


def _eol_counts(cells: dict) -> bool:
    """End-of-life is saved only when a route's rate is not 0 or blank (as in the
    dialog); a negative rate counts - it only flips credit and cost (EOL_ROUTES)."""
    return any(cells.get(f"{key}_rate") for key, _ in EOL_ROUTES)



def record_to_material_dict(record: dict) -> dict:
    """
    Convert a verified record into the exact dict format that
    StructureManagerWidget.add_material() expects - i.e. the same
    structure produced by MaterialDialog.get_values().

    db_original is the file's row (``_original``, kept by parse_excel), so
    material_flags.material_flag can tell later whether it was edited.
    """
    values = _record_values(record)
    original = record.get("_original")

    return {
        "values": values,
        "meta": {
            "source": "excel",
            "source_db_key": "",
            "db_original": build_excel_snapshot(original or record),
        },
        "state": {
            "included_in_carbon_emission": (_carbon(values).get("value") or 0) > 0
                                           and bool(_carbon(values).get("unit")),
            "included_in_end_of_life": values["end_of_life"] is not None,
        },
        # Top-level routing/control flags - consumed before add_material() is called
        "_force_overwrite": bool(record.get("_duplicate_name", False)),
        "_component": record.get("component", "").strip(),
        "_chunk_key": record.get("_chunk_key", FALLBACK_CHUNK),
    }


# ---------------------------------------------------------------------------
# Step 4 - Pre-write engine validation
# ---------------------------------------------------------------------------


def _validate_for_engine(
    values_dict: dict,
    comp_name: str,
    chunk_key: str,
    manager,
    force_overwrite: bool = False,
) -> list[str]:
    """
    Enforces the EXACT rules from MaterialDialog.validate_and_accept()
    and StructureManagerWidget.open_dialog(). No more, no less.

    *values_dict* is the structured dict from record_to_material_dict()
    ({values, meta, state}).  Mutates values_dict["state"] in-place for
    auto-exclusions.
    Returns a list of block reasons - empty = safe to call add_material().

    HARD BLOCKS (row skipped entirely):
      1-2. whatever check_material() refuses  - the Add Material rules
      3. duplicate material_name in component - open_dialog warning block

    AUTO-EXCLUSIONS (row imports, flag silently set to False):
      4. state.included_in_carbon_emission → False if EF <= 0 or CF <= 0
    (End-of-life needs none: it is only saved when a rate is not 0 or blank)
    """
    v = values_dict.get("values", {})
    st = values_dict.get("state", {})

    # ── 1-2. the Add Material refusals (check_material errors) ──────────────
    reasons: list[str] = [
        message for level, _title, message, _off in check_material(
            name=v.get("material_name"),
            unit=v.get("unit"),
            quantity=v.get("quantity"),
            rate=v.get("rate"),
            carbon_on=st.get("included_in_carbon_emission") is True,
            carbon_den=_carbon(v).get("unit") or "",
            emission=_carbon(v).get("value"),
            conversion=carbon_cf(v),
            eol_on=st.get("included_in_end_of_life") is True,
            **eol_fields(v),
        )
        if level == "error"
    ]
    name = str(v.get("material_name", "")).strip()

    # ── 3. duplicate name ────────────────────────────────────────────────────
    # Skipped when force_overwrite=True (user explicitly checked a duplicate row)
    if name and manager is not None and not force_overwrite:
        try:
            existing_data = manager.controller.engine.fetch_chunk(chunk_key) or {}
            taken = {
                name_key(item.get("values", {}).get("material_name"))
                for item in existing_data.get(comp_name, [])
                if not item.get("state", {}).get("in_trash", False)
            }
            if name_key(name) in taken:
                reasons.append(
                    f'"{name}" already exists in "{comp_name}" - '
                    f"use a different name or choose Merge"
                )
        except Exception:
            pass  # can't check → allow through

    # Return early if hard blocks found - no point running auto-exclusions
    if reasons:
        return reasons

    state = values_dict.setdefault("state", {})

    # ── 4. carbon auto-exclusion ─────────────────────────────────────────────
    if state.get("included_in_carbon_emission") is True:
        try:
            ef = float(_carbon(v).get("value") or 0)
        except (ValueError, TypeError):
            ef = 0.0
        cf = carbon_cf(v) or 0
        if ef <= 0 or cf <= 0:
            state["included_in_carbon_emission"] = False

    return reasons


# (internal_field, header_label, numeric_only)
IMPORT_COLUMNS: list[tuple[str, str, bool]] = [
    ("_issues", "Status", False),  # first: the reason sits beside the tick box
    ("src_id", "ID", False),
    ("name", "Name *", False),
    ("quantity", "Quantity *", True),
    ("unit", "Unit *", False),
    ("rate", "Rate *", True),
    ("rate_src", "Rate Source", False),
    ("carbon_emission", "Carbon EF", True),
    ("carbon_emission_units_den", "Carbon Unit", False),
    ("conversion_factor", "Conversion Factor", True),
    ("carbon_emission_src", "Carbon EF Source", False),
    ("reuse_pct", "Reuse %", True),
    ("reuse_rate", "Reuse Rate", True),
    ("scrap_pct", "Scrap %", True),
    ("scrap_rate", "Scrap Rate", True),
    ("dumping_rate", "Dumping Rate", True),
]

# Col 0 is the selection checkbox; all IMPORT_COLUMNS data starts at col 1
_CB_COL = 0
_DATA_START = 1

# Issues column index - +1 because col 0 is the checkbox
_ISSUES_COL = (
    next(i for i, (f, _, _n) in enumerate(IMPORT_COLUMNS) if f == "_issues")
    + _DATA_START
)


# Status cell: "error" / "warn" decides the pill colour, "" draws no pill
_STATE_ROLE = Qt.UserRole + 2

_FIELD_LABEL = {f: lbl.rstrip(" *") for f, lbl, _n in IMPORT_COLUMNS}

# message start -> short pill text
_SHORT_WARNINGS = (
    ("Material Name is required", "Missing Name"),
    ("Please select a unit.", "Missing Unit"),
    ("Quantity must be", "Missing Quantity"),
    ("Rate (unit cost) is required", "Missing Rate"),
    ("Rate cannot be negative", "Negative rate"),
    ("Rate (unit cost) is 0", "Zero rate"),
    ("Please select a unit for the emission", "No carbon unit"),
    ("Emission factor is 0", "Zero carbon EF"),
    ("Conversion factor is 0", "Zero conversion"),
    ("Conversion factor is required", "Missing conversion"),
    ("Unit mismatch", "Check conversion"),
    ("End-of-life shares cannot", "Negative share"),
    ("Reuse and scrap shares add up", "Shares over 100%"),
    ("All end-of-life rates are zero", "No end-of-life"),
    ("Unknown unit", "Unknown unit"),
    ("CID#ID", "Duplicate ID"),
    ("Component '", "Merged component"),
)


def _short_issue(msg: str) -> str:
    """A few words for the pill; the full message stays in the tooltip."""
    m = re.match(r"'(\w+)' must be a number", msg)
    if m:
        return f"{_FIELD_LABEL.get(m[1], m[1])} not a number"
    for start, text in _SHORT_WARNINGS:
        if msg.startswith(start):
            return text
    if msg.startswith("Carbon unit saved as"):  # the saved unit is the point
        msg = "Saved as" + msg[len("Carbon unit saved as"):]
    # no short label: break at words, two lines at most, "…" when cut
    lines = textwrap.wrap(msg, 30) or [""]
    if len(lines) > 2:
        lines = [lines[0], textwrap.shorten(" ".join(lines[1:]), 30, placeholder="…")]
    return "\n".join(lines)


def _status(record: dict) -> tuple[str, str]:
    """(pill text, state) for a row; ("", "") when it has no problem.
    Errors win over warnings, warnings over an existing name."""
    errs = record.get("_errors") or []
    warns = record.get("_warnings") or []
    if errs:
        return (_short_issue(errs[0]) if len(errs) == 1 else f"{len(errs)} errors"), "error"
    if warns:
        return (_short_issue(warns[0]) if len(warns) == 1 else f"{len(warns)} warnings"), "warn"
    if record.get("_duplicate_name"):
        return "Name exists", "warn"
    return "", ""


class _StatusPillDelegate(QStyledItemDelegate):
    """Status column: the row's problem as a rounded pill in the danger or
    warning colours; nothing for a row that is fine."""

    # same fills the rows used to be tinted with
    _COLORS = {"error": ("danger", "cell-invalid-bg"), "warn": ("warning", "cell-warn-bg")}

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""  # cell background only; the pill is the text
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        colors = self._COLORS.get(index.data(_STATE_ROLE))
        if not text or not colors:
            return
        fg, bg = colors
        fm = opt.fontMetrics
        text_rect = fm.boundingRect(QRect(), Qt.AlignCenter, text)  # one or two lines
        pill = QRect(0, 0, text_rect.width() + 2 * SP2, text_rect.height() + SP1)
        pill.moveCenter(opt.rect.center())
        pill.moveLeft(opt.rect.left() + SP2)  # the cell's left padding
        radius = pill.height() / 2
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(get_token(bg)))
        painter.drawRoundedRect(pill, radius, radius)
        painter.setPen(QColor(get_token(fg)))
        painter.drawText(pill, Qt.AlignCenter, text)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width() + 2 * SP2, size.height())  # pill's own padding


# dialog values key ("group.key" for nested groups) -> import record field,
# for writing an edited row back
_DIALOG_TO_FIELD = {
    "src_id": "src_id",
    "material_name": "name",
    "quantity": "quantity",
    "unit": "unit",
    "rate": "rate",
    "rate_source": "rate_src",
    "carbon_emissions.value": "carbon_emission",
    "carbon_emissions.unit": "carbon_emission_units_den",
    "carbon_emissions.src": "carbon_emission_src",
    "cf": "conversion_factor",               # carbon's, worked out (see _cell_text)
    # End-of-life, as eol_fields gives it (rates per the material unit)
    **{f"eol.{k}": k for k in _EXCEL_EOL_KEYS},
}


def _cell_text(values: dict, key: str) -> str:
    """A dialog value (key may be a "group.key" path) as the text the import table holds.
    "cf" is carbon's conversion factor, worked out from the saved answers;
    "eol.<field>" an End-of-life field (see unit_resolver.eol_fields)."""
    if key == "cf":
        value = carbon_cf(values)
        return "" if value is None else _field_text(value)
    if key.startswith("eol."):
        value = eol_fields(values)[key[4:]]
        return "" if value is None else _field_text(value)
    if "." in key:
        group, key = key.split(".", 1)
        values = values.get(group) or {}
    value = values.get(key)
    return "" if value is None else _field_text(value)


# ---------------------------------------------------------------------------
# ImportComponentTable - one per component group box
# ---------------------------------------------------------------------------


class ImportComponentTable(QTableWidget):
    """
    Table for one component's rows inside the preview window.
    - Col 0 is a selection checkbox (disabled for error rows).
    - Double-clicking a row edits it in the Add Material dialog, then re-validates it.
    """

    selection_changed = Signal()

    def __init__(self, component_name: str, rows: list[dict], parent=None):
        super().__init__(parent)
        self.component_name = component_name
        self._rows = rows
        # set by ImportPreviewWindow: record -> name already in the project?
        self.name_exists = None

        # Col 0 = checkbox; cols 1..N = IMPORT_COLUMNS
        self.setColumnCount(len(IMPORT_COLUMNS) + _DATA_START)
        self.setHorizontalHeaderLabels([""] + [lbl for _, lbl, _ in IMPORT_COLUMNS])


        # Show the Excel CID# column name on header hover (data cols only)
        for col, (field, _, _n) in enumerate(IMPORT_COLUMNS):
            actual_col = col + _DATA_START
            if field != "_issues":
                cid_name = next(
                    (k for k, v in CID_TO_INTERNAL.items() if v == field), field
                )
                self.horizontalHeaderItem(actual_col).setToolTip(
                    f"Excel column: CID#{cid_name}"
                )

        self.setTextElideMode(Qt.ElideNone)
        self.setEditTriggers(QTableWidget.NoEditTriggers)  # edited in MaterialDialog
        fit_to_contents(self)
        # widths from the header labels, like every other table
        # (assets/themes/column_style.py); "Status" sizes to its pills
        apply_column_style(self, {_ISSUES_COL: "misc"})

        self.setItemDelegateForColumn(_ISSUES_COL, _StatusPillDelegate(self))

        self._valid_core_only: bool = False
        QTimer.singleShot(0, self._populate)
        self.itemChanged.connect(self._on_item_changed)
        self.cellDoubleClicked.connect(self._on_cell_double_clicked)

    # -- build ----------------------------------------------------------------

    def _populate(self):
        self.blockSignals(True)
        self.setRowCount(0)
        for rows_idx, record in enumerate(self._rows):
            if self._valid_core_only and record.get("_errors"):
                continue
            self._append_record(record, rows_idx)
        self.blockSignals(False)
        self._update_height()
        self.updateGeometry()
        self.selection_changed.emit()  # rows exist now: refresh the counts

    def _append_record(self, record: dict, rows_idx: int):
        row = self.rowCount()
        self.insertRow(row)

        errs = record.get("_errors", [])
        warns = record.get("_warnings", [])
        is_dup = bool(record.get("_duplicate_name")) and not bool(errs)
        has_error = bool(errs)
        status, state = _status(record)  # pill in the Status cell; rows are not tinted

        # Full detail shown as tooltip on hover
        all_issues = errs + warns
        dup_note = (
            "Name already exists in this component - unchecked by default. Check to force-import."
            if is_dup
            else ""
        )
        tooltip_parts = (
            ["\n".join(f"• {m}" for m in all_issues)] if all_issues else []
        ) + ([dup_note] if dup_note else [])
        tooltip = "\n".join(tooltip_parts)

        # Col 0 - selection checkbox
        cb_item = QTableWidgetItem()
        if has_error:
            # Error rows: visible but not checkable
            cb_item.setFlags(Qt.ItemIsEnabled)
            cb_item.setCheckState(Qt.Unchecked)
        else:
            cb_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            # Duplicate rows default to unchecked; all others default to checked
            cb_item.setCheckState(Qt.Unchecked if is_dup else Qt.Checked)
        cb_item.setData(Qt.UserRole + 1, rows_idx)  # rows index stored here
        self.setItem(row, _CB_COL, cb_item)

        # Data cols (shifted by _DATA_START)
        for col, (field, _, _numeric) in enumerate(IMPORT_COLUMNS):
            actual_col = col + _DATA_START
            if field == "_issues":
                item = QTableWidgetItem(status)
                item.setData(_STATE_ROLE, state)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            else:
                item = QTableWidgetItem(str(record.get(field, "") or ""))
                item.setData(Qt.UserRole, field)

            if tooltip:
                item.setToolTip(tooltip)

            self.setItem(row, actual_col, item)

    # -- edit sync ------------------------------------------------------------

    def _on_cell_double_clicked(self, row: int, col: int):
        if col != _CB_COL:  # the tick box keeps its own click
            self.edit_row(row)

    def edit_row(self, table_row: int):
        """Edit a row in the Add Material dialog (unlocked: fixing values is
        the point here) and write the result back into the row's cells."""
        cb = self.item(table_row, _CB_COL)
        rows_idx = cb.data(Qt.UserRole + 1) if cb else None
        if rows_idx is None or rows_idx >= len(self._rows):
            return
        record = self._rows[rows_idx]
        data = record_to_material_dict(record)
        data["state"]["allow_edit_checked"] = True
        # parented to the window, not the table: main.qss strips the borders
        # of every QLineEdit inside a QTableView (in-cell editors)
        dialog = MaterialDialog(
            self.component_name, self.window(), data=data, show_sor_info=False,
        )
        if not dialog.exec():
            return
        result = dialog.get_values()
        cols = {f: c + _DATA_START for c, (f, _l, _n) in enumerate(IMPORT_COLUMNS)}
        self.blockSignals(True)
        for key, field in _DIALOG_TO_FIELD.items():
            text = _cell_text(result["values"], key)
            record[field] = text
            item = self.item(table_row, cols[field])
            if item:
                item.setText(text)
        self.blockSignals(False)
        self._revalidate_row(table_row, rows_idx)

    def _on_item_changed(self, item: QTableWidgetItem):
        # Checkbox column - only notify selection change
        if item.column() == _CB_COL:
            self.selection_changed.emit()
            return

        field = item.data(Qt.UserRole)
        if not field:
            return
        # rows_idx is stored on the checkbox item in col 0
        cb = self.item(item.row(), _CB_COL)
        rows_idx = cb.data(Qt.UserRole + 1) if cb else None
        if rows_idx is None:
            rows_idx = item.row()
        if rows_idx < len(self._rows):
            self._rows[rows_idx][field] = item.text().strip()
            self._revalidate_row(item.row(), rows_idx)

    @staticmethod
    def _verify_record(record: dict):
        """Re-run the import checks on one record, in place."""
        # Preserve routing keys set during initial parse - don't let the
        # synthetic sheet name "_" overwrite them with the fallback chunk.
        saved_chunk = record.get("_chunk_key")
        saved_fallback = record.get("_is_fallback_chunk")
        saved_component = record.get("component")
        record["_errors"] = []
        record["_warnings"] = []
        verify_schema({record.get("component", "_"): [record]})
        # Restore routing keys in case verify_schema overwrote them
        if saved_chunk is not None:
            record["_chunk_key"] = saved_chunk
        if saved_fallback is not None:
            record["_is_fallback_chunk"] = saved_fallback
        # ...and the component: re-checked as an unknown "sheet" it would
        # become "<component> - <component>" and import into a new component
        if saved_component is not None:
            record["component"] = saved_component

    def _revalidate_row(self, table_row: int, rows_idx: int):
        record = self._rows[rows_idx]
        self._verify_record(record)

        # the name may have been edited: check it against the project again
        was_dup = bool(record.get("_duplicate_name"))
        if self.name_exists is not None:
            record["_duplicate_name"] = (
                not record.get("_errors") and self.name_exists(record)
            )
        became_dup = record.get("_duplicate_name") and not was_dup

        errs = record.get("_errors", [])
        warns = record.get("_warnings", [])
        has_error = bool(errs)
        status, state = _status(record)

        all_issues = errs + warns
        tooltip = "\n".join(f"• {m}" for m in all_issues) if all_issues else ""

        self.blockSignals(True)
        for col in range(self.columnCount()):
            if col == _CB_COL:
                continue
            it = self.item(table_row, col)
            if it:
                it.setToolTip(tooltip)
        status_item = self.item(table_row, _ISSUES_COL)
        if status_item:
            status_item.setText(status)
            status_item.setData(_STATE_ROLE, state)
        # If the row gained an error, disable its checkbox; if fixed, re-enable
        cb = self.item(table_row, _CB_COL)
        if cb:
            if has_error:
                cb.setFlags(Qt.ItemIsEnabled)
                cb.setCheckState(Qt.Unchecked)
            else:
                cb.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                if became_dup:
                    # like on open: an existing name is only overwritten when ticked
                    cb.setCheckState(Qt.Unchecked)
        self.blockSignals(False)
        self.selection_changed.emit()

    # -- filter ---------------------------------------------------------------

    def apply_valid_qty_filter(self, enabled: bool):
        """Show/hide rows where Name, Quantity, Rate, or Unit are missing/zero."""
        self._valid_core_only = enabled
        self._populate()

    # -- sizing ---------------------------------------------------------------

    def _update_height(self):
        """Let the layout engine know our preferred height changed."""
        self.updateGeometry()

    # -- selection ------------------------------------------------------------

    def set_all_checked(self, checked: bool):
        """Check or uncheck all rows that are selectable (no errors)."""
        self.blockSignals(True)
        for row in range(self.rowCount()):
            cb = self.item(row, _CB_COL)
            if cb and (cb.flags() & Qt.ItemIsUserCheckable):
                cb.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.blockSignals(False)
        self.selection_changed.emit()

    def selectable_count(self) -> int:
        """Rows that can be checked (no errors)."""
        return sum(
            1
            for row in range(self.rowCount())
            if self.item(row, _CB_COL)
            and (self.item(row, _CB_COL).flags() & Qt.ItemIsUserCheckable)
        )

    def selected_count(self) -> int:
        """Rows currently checked."""
        return sum(
            1
            for row in range(self.rowCount())
            if self.item(row, _CB_COL)
            and self.item(row, _CB_COL).checkState() == Qt.Checked
        )

    def get_selected_valid_records(self) -> list[dict]:
        """Records that are checked AND have no errors."""
        result = []
        for row in range(self.rowCount()):
            cb = self.item(row, _CB_COL)
            if not cb or cb.checkState() != Qt.Checked:
                continue
            rows_idx = cb.data(Qt.UserRole + 1)
            if rows_idx is not None and rows_idx < len(self._rows):
                rec = self._rows[rows_idx]
                if not rec.get("_errors"):
                    result.append(rec)
        return result

    # -- export ---------------------------------------------------------------

    def get_valid_records(self) -> list[dict]:
        return [r for r in self._rows if not r.get("_errors")]

    def error_count(self) -> int:
        return sum(1 for r in self._rows if r.get("_errors"))

    def warn_count(self) -> int:
        return sum(1 for r in self._rows if _is_warning(r))


# ---------------------------------------------------------------------------
# ComponentBlock - group box with a select-all header and one ImportComponentTable
# ---------------------------------------------------------------------------


class ComponentBlock(TableCard):
    """
    One component's rows in a table card, like the Construction Works tables:

        ┌────────────────────────────────────────────────┐
        │  Component Name  ·  3 / 5 selected  [☑ Select all] │  ← heading row
        │  ImportComponentTable                           │
        └────────────────────────────────────────────────┘
    """

    selection_changed = Signal()

    def __init__(
        self, comp_name: str, comp_rows: list[dict], is_uncat: bool = False, parent=None
    ):
        self._tbl = ImportComponentTable(comp_name, comp_rows)
        super().__init__(self._tbl, comp_name, parent)
        self.setProperty("uncat", is_uncat)  # main.qss greys the title
        self._count_lbl = self.count_lbl

        # select-all sits at the end of the card's heading row
        self._chk = QCheckBox("Select all")
        self._chk.setTristate(True)  # tristate for visual only; click logic below
        self._head.addWidget(self._chk)
        bl = self.layout()

        # ── Empty placeholder (shown when filter hides everything) ────────
        self._empty_lbl = QLabel(
            "All rows hidden by filter (missing/zero Name, Quantity, Rate, or Unit)."
        )
        self._empty_lbl.setObjectName("importEmpty")
        self._empty_lbl.setContentsMargins(SP3, SP2, SP3, SP2)
        self._empty_lbl.setVisible(False)
        bl.addWidget(self._empty_lbl)

        # ── Connections ───────────────────────────────────────────────────
        self._tbl.selection_changed.connect(self._on_table_selection_changed)
        self._chk.clicked.connect(self._on_chk_clicked)

        self._update_chk()

    # -- internal -------------------------------------------------------------

    def _on_table_selection_changed(self):
        self._update_chk()
        self.selection_changed.emit()

    def _on_chk_clicked(self):
        """Check all if not fully selected; uncheck all if fully selected."""
        sel = self._tbl.selected_count()
        total = self._tbl.selectable_count()
        self._tbl.set_all_checked(sel < total)

    def _update_chk(self):
        sel = self._tbl.selected_count()
        total = self._tbl.selectable_count()
        self.set_count(f"{sel} / {total} selected")
        self._chk.blockSignals(True)
        if total == 0 or sel == 0:
            self._chk.setCheckState(Qt.Unchecked)
        elif sel == total:
            self._chk.setCheckState(Qt.Checked)
        else:
            self._chk.setCheckState(Qt.PartiallyChecked)
        self._chk.blockSignals(False)

    # -- public ---------------------------------------------------------------

    def set_all_checked(self, checked: bool):
        self._tbl.set_all_checked(checked)

    def apply_valid_qty_filter(self, enabled: bool):
        self._tbl.apply_valid_qty_filter(enabled)
        has_rows = self._tbl.rowCount() > 0
        self._tbl.setVisible(has_rows)
        self._empty_lbl.setVisible(not has_rows)
        self._update_chk()

    def selected_count(self) -> int:
        return self._tbl.selected_count()

    def selectable_count(self) -> int:
        return self._tbl.selectable_count()

    def get_selected_valid_records(self) -> list[dict]:
        return self._tbl.get_selected_valid_records()

    def error_count(self) -> int:
        return self._tbl.error_count()

    def warn_count(self) -> int:
        return self._tbl.warn_count()


# ---------------------------------------------------------------------------
# SheetPreviewWidget - scroll area containing one group box per component
# ---------------------------------------------------------------------------


class SheetPreviewWidget(QWidget):
    """
    Groups rows by CID#Component into ComponentBlock instances.
    """

    selection_changed = Signal()

    def __init__(self, rows: list[dict], parent=None):
        super().__init__(parent)
        self._all_rows = rows
        self._component_blocks: dict[str, ComponentBlock] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # EC2: sheet had headers but no data rows
        if not rows:
            lbl = QLabel("This sheet has no data rows.")
            lbl.setObjectName("importEmpty")
            outer.setContentsMargins(SP3, SP3, SP3, SP3)
            outer.addWidget(lbl)
            return

        # ── Scroll area with one ComponentBlock per component ─────────────
        # Group rows by component name
        grouped: dict[str, list[dict]] = {}
        for record in rows:
            comp = record.get("component", "").strip() or UNCATEGORISED
            grouped.setdefault(comp, []).append(record)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        cl = QVBoxLayout(container)
        cl.setSpacing(SP4)  # gap between table cards, as on the tab pages
        cl.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(container)
        outer.addWidget(scroll, stretch=1)

        # Render named components first, Uncategorised pinned to bottom
        ordered = [c for c in grouped if c != UNCATEGORISED]
        if UNCATEGORISED in grouped:
            ordered.append(UNCATEGORISED)

        for comp_name in ordered:
            comp_rows = grouped[comp_name]
            is_uncat = comp_name == UNCATEGORISED

            if is_uncat and len(ordered) > 1:
                divider = QFrame()
                divider.setFrameShape(QFrame.HLine)
                divider.setFrameShadow(QFrame.Sunken)
                cl.addWidget(divider)

            block = ComponentBlock(comp_name, comp_rows, is_uncat=is_uncat)
            block.selection_changed.connect(self._on_block_selection_changed)
            cl.addWidget(block)
            self._component_blocks[comp_name] = block

        cl.addStretch()

    # -- internal -------------------------------------------------------------

    def _on_block_selection_changed(self):
        self.selection_changed.emit()

    # -- public ---------------------------------------------------------------

    def set_all_checked(self, checked: bool):
        for block in self._component_blocks.values():
            block.set_all_checked(checked)

    def selected_count(self) -> int:
        return sum(b.selected_count() for b in self._component_blocks.values())

    def selectable_count(self) -> int:
        return sum(b.selectable_count() for b in self._component_blocks.values())

    def apply_valid_qty_filter(self, enabled: bool):
        for block in self._component_blocks.values():
            block.apply_valid_qty_filter(enabled)

    def get_selected_valid_records(self) -> list[dict]:
        result = []
        for block in self._component_blocks.values():
            result.extend(block.get_selected_valid_records())
        return result

    def get_valid_records(self) -> list[dict]:
        """Kept for backward compatibility - returns all non-error records."""
        result = []
        for block in self._component_blocks.values():
            for rec in block._tbl._rows:
                if not rec.get("_errors"):
                    result.append(rec)
        return result

    def error_count(self) -> int:
        return sum(b.error_count() for b in self._component_blocks.values())

    def warn_count(self) -> int:
        return sum(b.warn_count() for b in self._component_blocks.values())

    @property
    def _rows(self) -> list[dict]:
        """Expose all rows for _collect compatibility."""
        return self._all_rows


class DuplicateComponentDialog(QDialog):
    """
    Shown when incoming component names already exist in the engine data.
    For each conflict the user picks: Merge (append) or Rename (auto-suffix).
    """

    MERGE = "merge"
    RENAME = "rename"

    def __init__(self, conflicts: list[str], parent=None):
        """
        conflicts: list of component names that already exist in the chunk.
        """
        super().__init__(parent)
        self.setWindowTitle("Duplicate Component Names")
        self.setMinimumWidth(520)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self._choices: dict[str, str] = {}  # comp_name → MERGE | RENAME

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(20, 16, 20, 16)

        desc = QLabel(
            "The following component name(s) already exist in the target chunk.\n"
            "Choose what to do for each:"
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)


        for comp in conflicts:
            box = QGroupBox(comp)
            bl = QHBoxLayout(box)
            bg = QButtonGroup(box)

            merge_rb = QRadioButton("Merge  (append rows into existing component)")
            rename_rb = QRadioButton("Rename  (import as new component with suffix)")
            merge_rb.setChecked(True)
            bg.addButton(merge_rb)
            bg.addButton(rename_rb)
            bl.addWidget(merge_rb)
            bl.addWidget(rename_rb)
            layout.addWidget(box)

            # Store reference so we can read it on accept
            self._choices[comp] = self.MERGE
            merge_rb.toggled.connect(
                lambda checked, c=comp: (
                    self._choices.__setitem__(c, self.MERGE) if checked else None
                )
            )
            rename_rb.toggled.connect(
                lambda checked, c=comp: (
                    self._choices.__setitem__(c, self.RENAME) if checked else None
                )
            )

        btn_row = QHBoxLayout()
        ok_btn = QPushButton("Continue")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def get_choices(self) -> dict[str, str]:
        """Returns {component_name: 'merge' | 'rename'}"""
        return dict(self._choices)


def _build_metadata_tab(metadata: list[dict]) -> QWidget:
    """Read-only widget displaying Metadata sheet key→value pairs as label rows."""
    w = QWidget()
    outer = QVBoxLayout(w)
    outer.setContentsMargins(16, 16, 16, 16)
    outer.setSpacing(8)

    if not metadata:
        lbl = QLabel("No metadata entries.")
        lbl.setObjectName("importEmpty")
        outer.addWidget(lbl)
        outer.addStretch()
        return w

    for entry in metadata:
        row_w = QWidget()
        row_l = QHBoxLayout(row_w)
        row_l.setContentsMargins(0, 0, 0, 0)
        row_l.setSpacing(12)

        key_lbl = QLabel(f"<b>{entry.get('key', '')}</b>")
        key_lbl.setFixedWidth(160)

        val_lbl = QLabel(entry.get("value", "") or "-")
        val_lbl.setObjectName("statLabel")

        row_l.addWidget(key_lbl)
        row_l.addWidget(val_lbl, stretch=1)
        outer.addWidget(row_w)

    outer.addStretch()
    return w


class ImportPreviewWindow(QDialog):
    """
    Main preview dialog.

    One tab per sheet.  Footer shows error / warning summary.
    "Import Valid Rows" skips rows that still have errors.
    "Import All" imports everything (errors included - user accepted risk).
    """

    def __init__(
        self,
        parsed: dict[str, list[dict]],
        existing_components: dict[str, set[str]] | None = None,
        manager=None,
        metadata: list[dict] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Import Preview - Review & Correct")
        self.setMinimumSize(900, 500)
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowTitleHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint
            | Qt.WindowMaximizeButtonHint
        )
        self._parsed = parsed
        self._sheet_tables: dict[str, SheetPreviewWidget] = {}
        self._existing_components: dict[str, set[str]] = existing_components or {}
        self._manager = manager

        root = QVBoxLayout(self)
        root.setSpacing(6)
        root.setContentsMargins(12, 12, 12, 12)

        # ── Top bar: info + select-all + filter ───────────────────────────────
        top_bar = QHBoxLayout()

        info = QLabel("<b>Double-click</b> a row to edit it.")
        info.setWordWrap(True)
        info.setObjectName("statLabel")
        top_bar.addWidget(info, stretch=1)

        # Global select-all checkbox
        self._select_all_chk = QCheckBox("Select all")
        self._select_all_chk.setTristate(True)
        self._select_all_chk.setToolTip(
            "Check / uncheck every selectable row across all sheets"
        )
        self._select_all_chk.clicked.connect(self._on_select_all_clicked)
        top_bar.addWidget(self._select_all_chk)

        self._select_all_count_lbl = QLabel()
        self._select_all_count_lbl.setObjectName("cardCount")
        top_bar.addWidget(self._select_all_count_lbl)

        top_bar.addSpacing(16)

        self._qty_chk = QCheckBox("Valid rows only")
        self._qty_chk.setChecked(False)
        self._qty_chk.setToolTip(
            "Hide rows where Name, Quantity, Rate, or Unit are missing or zero"
        )
        self._qty_chk.toggled.connect(self._on_qty_filter_changed)
        top_bar.addWidget(self._qty_chk)

        root.addLayout(top_bar)

        # ── Pre-mark rows whose name already exists in the engine ────────────
        self._chunk_cache: dict[str, dict] = {}
        for _rows in parsed.values():
            for rec in _rows:
                if not rec.get("_errors") and self._name_exists(rec):
                    rec["_duplicate_name"] = True

        # flagged items and sheets, right above the tabs whose * it explains;
        # text set in _refresh_summary, shown only when any
        self._star_note = QLabel()
        self._star_note.setObjectName("statLabel")
        root.addWidget(self._star_note)

        # ── Tabs - one per sheet ─────────────────────────────────────────────
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, stretch=1)

        for sheet_name, rows in parsed.items():
            widget = SheetPreviewWidget(rows)
            widget.selection_changed.connect(self._on_selection_changed)
            for block in widget._component_blocks.values():
                block._tbl.name_exists = self._name_exists  # re-checked on edit
            self._sheet_tables[sheet_name] = widget

            tab_label = self._tab_label(sheet_name, rows)
            self.tabs.addTab(widget, tab_label)

        # Metadata tab - read-only, shown only when sheet was present
        if metadata:
            self.tabs.addTab(_build_metadata_tab(metadata), "Metadata")

        # ── Summary label ────────────────────────────────────────────────────
        self._summary_lbl = QLabel()

        # ── Buttons ──────────────────────────────────────────────────────────
        # the totals and the import button share one line
        btn_row = QHBoxLayout()

        self._import_valid_btn = QPushButton("Import Items")
        self._import_valid_btn.setToolTip(
            "Import selected items - items with errors are always skipped, warnings are included"
        )
        self._import_valid_btn.clicked.connect(self._on_import_valid)

        btn_row.addWidget(self._summary_lbl)
        btn_row.addStretch()
        btn_row.addWidget(self._import_valid_btn)
        root.addLayout(btn_row)

        self._refresh_summary()  # after the button exists, so its label is set too

    # -- helpers --------------------------------------------------------------

    def _name_exists(self, rec: dict) -> bool:
        """True when the project already has this name in the row's component
        (case-insensitive, trashed items ignored)."""
        engine = getattr(getattr(self._manager, "controller", None), "engine", None)
        chunk_key = rec.get("_chunk_key", FALLBACK_CHUNK)
        comp = rec.get("component", "").strip()
        name = name_key(rec.get("name"))
        if engine is None or not name or not comp:
            return False
        if chunk_key not in self._chunk_cache:
            try:
                self._chunk_cache[chunk_key] = engine.fetch_chunk(chunk_key) or {}
            except Exception:
                self._chunk_cache[chunk_key] = {}
        return any(
            name_key(item.get("values", {}).get("material_name")) == name
            for item in self._chunk_cache[chunk_key].get(comp, [])
            if not item.get("state", {}).get("in_trash", False)
        )

    def _on_qty_filter_changed(self, enabled: bool):
        for widget in self._sheet_tables.values():
            widget.apply_valid_qty_filter(enabled)
        self._on_selection_changed()

    def _on_selection_changed(self):
        """Called whenever any row checkbox changes - update top-level state."""
        self._refresh_summary()

    def _on_select_all_clicked(self):
        sel = sum(w.selected_count() for w in self._sheet_tables.values())
        total = sum(w.selectable_count() for w in self._sheet_tables.values())
        check = sel < total
        for widget in self._sheet_tables.values():
            widget.set_all_checked(check)

    def _tab_label(self, sheet_name: str, rows: list[dict]) -> str:
        name = sheet_name.removeprefix("CAT#")  # display only; the sheet keeps it
        if not rows:
            return name
        flagged = sum(1 for r in rows if r.get("_errors") or _is_warning(r))
        if flagged:
            # * marks a sheet that has errors (not only warnings)
            star = "*" if any(r.get("_errors") for r in rows) else ""
            return f"{name} ({flagged}{star})"  # the count is explained under the totals
        return name

    def _refresh_summary(self):
        total = sum(len(rows) for rows in self._parsed.values())
        errs = sum(w.error_count() for w in self._sheet_tables.values())
        warns = sum(w.warn_count() for w in self._sheet_tables.values())
        valid = total - errs
        sel = sum(w.selected_count() for w in self._sheet_tables.values())
        selectable = sum(w.selectable_count() for w in self._sheet_tables.values())

        self._summary_lbl.setText(
            f"Total rows: <b>{total}</b>  |  "
            f"<span style='color:{get_token('danger')}'>Errors: {errs}</span>  |  "
            f"<span style='color:{get_token('warning')}'>Warnings: {warns}</span>  |  "
            f"<span style='color:{get_token('success')}'>Valid: {valid}</span>  |  "
            f"<b>Selected: {sel}</b>"
        )

        # Tab labels follow the rows, so fixing a row by editing updates them
        flagged_rows = flagged_sheets = 0
        has_errors = False
        for sheet_name, widget in self._sheet_tables.items():
            rows = self._parsed[sheet_name]
            self.tabs.setTabText(self.tabs.indexOf(widget), self._tab_label(sheet_name, rows))
            n = sum(1 for r in rows if r.get("_errors") or _is_warning(r))
            flagged_rows += n
            flagged_sheets += n > 0
            has_errors |= any(r.get("_errors") for r in rows)  # a tab shows *
        self._star_note.setText(
            f"{flagged_rows} item{'s' if flagged_rows != 1 else ''} in "
            f"{flagged_sheets} sheet{'s' if flagged_sheets != 1 else ''} "
            f"{'are' if flagged_rows != 1 else 'is'} with errors or warnings"
            + (". Sheets marked * have errors." if has_errors else "")
        )
        self._star_note.setVisible(flagged_rows > 0)

        # Update import button label
        if hasattr(self, "_import_valid_btn"):
            self._import_valid_btn.setText(f"Import {sel} Item{'s' if sel != 1 else ''}")
            self._import_valid_btn.setEnabled(sel > 0)

        # Update top-level select-all checkbox
        if hasattr(self, "_select_all_chk"):
            self._select_all_count_lbl.setText(f"({sel} / {selectable})")
            self._select_all_chk.blockSignals(True)
            if selectable == 0 or sel == 0:
                self._select_all_chk.setCheckState(Qt.Unchecked)
            elif sel == selectable:
                self._select_all_chk.setCheckState(Qt.Checked)
            else:
                self._select_all_chk.setCheckState(Qt.PartiallyChecked)
            self._select_all_chk.blockSignals(False)

    # -- actions --------------------------------------------------------------

    def _collect(self) -> dict[str, dict[str, list[dict]]] | None:
        """
        Returns { chunk_key: { component_name: [material_dict, …] } }
        or None if the user cancelled the duplicate-resolution dialog.

        Only collects rows that are both selected AND have no errors.
        """
        # Build raw grouped data first
        raw: dict[str, dict[str, list[dict]]] = {}
        for sheet_name, widget in self._sheet_tables.items():
            records = widget.get_selected_valid_records()
            for record in records:
                mat = record_to_material_dict(record)
                chunk = mat.pop("_chunk_key", FALLBACK_CHUNK)
                comp = mat.pop("_component", "") or sheet_name
                raw.setdefault(chunk, {}).setdefault(comp, []).append(mat)

        # Detect duplicate component names against existing engine data
        conflicts: list[str] = []
        for chunk_key, components in raw.items():
            existing = self._existing_components.get(chunk_key, set())
            for comp_name in components:
                if comp_name in existing:
                    conflicts.append(comp_name)

        choices: dict[str, str] = {}
        if conflicts:
            dlg = DuplicateComponentDialog(conflicts, parent=self)
            if dlg.exec() != QDialog.Accepted:
                return None
            choices = dlg.get_choices()

        # Apply rename choices - auto-suffix with " (Imported)"
        # and increment if that also clashes
        result: dict[str, dict[str, list[dict]]] = {}
        for chunk_key, components in raw.items():
            existing = self._existing_components.get(chunk_key, set())
            for comp_name, rows in components.items():
                action = choices.get(comp_name, DuplicateComponentDialog.MERGE)
                if comp_name in existing and action == DuplicateComponentDialog.RENAME:
                    base = f"{comp_name} (Imported)"
                    candidate = base
                    counter = 2
                    while candidate in existing or candidate in result.get(
                        chunk_key, {}
                    ):
                        candidate = f"{base} {counter}"
                        counter += 1
                    final_name = candidate
                else:
                    final_name = comp_name
                result.setdefault(chunk_key, {}).setdefault(final_name, []).extend(rows)

        return result

    def _on_import_valid(self):
        data = self._collect()
        if data is None:
            return
        total = sum(len(rows) for comp in data.values() for rows in comp.values())
        if total == 0:
            QMessageBox.warning(
                self,
                "Nothing to Import",
                "No rows selected for import, or all selected rows have errors.",
            )
            return
        imported, skipped, failures = _emit_result(data, self._manager)
        self._show_import_result(imported, skipped, failures)
        self.accept()

    def _show_import_result(self, imported: int, skipped: int, failures: list[str]):
        if not failures:
            QMessageBox.information(
                self, "Import Complete", f"{imported} item(s) imported."
            )
            return

        full_text = "\n".join(f"• {f}" for f in failures)

        dlg = QDialog(self)
        dlg.setWindowTitle("Import Complete with Issues")
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        dlg.setMinimumWidth(560)

        # Bound height to 70% of screen so it never goes off-screen
        screen = QApplication.primaryScreen().availableGeometry()
        dlg.setMaximumHeight(int(screen.height() * 0.70))

        layout = QVBoxLayout(dlg)
        layout.setSpacing(10)

        summary = QLabel(
            f"<b>{imported}</b> item(s) imported.  " f"<b>{skipped}</b> item(s) skipped:"
        )
        layout.addWidget(summary)


        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(full_text)
        txt.setMinimumHeight(180)
        layout.addWidget(txt)

        btn_row = QHBoxLayout()
        copy_btn = QPushButton("Copy to Clipboard")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(full_text))
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(copy_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        dlg.exec()


# ---------------------------------------------------------------------------
# Output - replace print() with your controller / engine write call
# ---------------------------------------------------------------------------


def _emit_result(
    data: dict[str, dict[str, list[dict]]],
    manager=None,
) -> tuple[int, int, list[str]]:
    """
    Write imported rows into the engine via StructureManagerWidget.add_material().
    Returns (imported_count, skipped_count, failure_messages).

    If *manager* is None (standalone / test mode), falls back to printing.
    """
    if manager is None:
        print("\n===== IMPORT RESULT =====")
        for chunk_key, components in data.items():
            print(f"\n[chunk: {chunk_key}]")
            for comp_name, rows in components.items():
                print(f"  [component: {comp_name}]  ({len(rows)} rows)")
                for row in rows:
                    try:
                        print("   ", json.dumps(row, ensure_ascii=False))
                    except (UnicodeEncodeError, UnicodeDecodeError):
                        print("   ", json.dumps(row, ensure_ascii=True))
        print("=========================\n")
        return (
            len([r for c in data.values() for rows in c.values() for r in rows]),
            0,
            [],
        )

    imported = 0
    skipped = 0
    failures: list[str] = []

    # Validate controller and engine are alive before touching anything
    if not manager or not getattr(manager, "controller", None):
        return 0, 0, ["Import aborted: manager has no controller."]
    if not getattr(manager.controller, "engine", None):
        return 0, 0, ["Import aborted: controller has no engine."]

    # Track names added during this import batch to catch within-sheet duplicates
    # Key: (chunk_key, comp_name) → set of lowercased material_names written so far
    _batch_seen: dict[tuple, set] = {}

    for chunk_key, components in data.items():
        for comp_name, rows in components.items():

            # Ensure component bucket exists before writing any rows
            try:
                current = manager.controller.engine.fetch_chunk(chunk_key) or {}
                if comp_name not in current:
                    current[comp_name] = []
                    manager.controller.engine.stage_update(
                        chunk_name=chunk_key, data=current
                    )
            except Exception as exc:
                failures.append(
                    f"[{chunk_key} / {comp_name}] Could not initialise component: {exc}"
                )
                skipped += len(rows)
                continue

            batch_key = (chunk_key, comp_name)
            _batch_seen.setdefault(batch_key, set())

            for row_idx, values_dict in enumerate(rows):
                mat_name = values_dict.get("values", {}).get("material_name", f"row {row_idx + 1}")
                try:
                    # --- Within-batch duplicate check ------------------------
                    if name_key(mat_name) in _batch_seen[batch_key]:
                        failures.append(
                            f'[{comp_name}] "{mat_name}" skipped - '
                            f"duplicate name in this import batch"
                        )
                        skipped += 1
                        continue

                    # --- Pre-write validation --------------------------------
                    force_overwrite = bool(values_dict.pop("_force_overwrite", False))
                    reasons = _validate_for_engine(
                        values_dict,
                        comp_name,
                        chunk_key,
                        manager,
                        force_overwrite=force_overwrite,
                    )
                    if reasons:
                        failures.append(
                            f'[{comp_name}] "{mat_name}" skipped - '
                            + "; ".join(reasons)
                        )
                        skipped += 1
                        continue

                    # --- Write to engine -------------------------------------
                    if force_overwrite:
                        # Update the existing entry in-place (overwrite)
                        included_carbon = values_dict["state"].get("included_in_carbon_emission", False)
                        included_recycle = values_dict["state"].get("included_in_end_of_life", False)

                        # Preserve SOR reference ID
                        _ref_id = values_dict.get("values", {}).get("src_id")

                        _engine = manager.controller.engine
                        _chunk_data = _engine.fetch_chunk(chunk_key) or {}
                        _items = _chunk_data.get(comp_name, [])
                        _name_lower = name_key(mat_name)
                        _found = False

                        for _item in _items:
                            _ev = name_key(
                                _item.get("values", {}).get("material_name"))
                            if _ev == _name_lower and not _item.get("state", {}).get(
                                "in_trash", False
                            ):
                                _item["values"] = dict(values_dict["values"])
                                _item["meta"]["modified_on"] = _dt.datetime.now().isoformat()
                                _item["meta"]["source"] = "excel"  # re-import resets to clean excel
                                _item["meta"]["db_original"] = values_dict["meta"].get("db_original", {})
                                _item["state"]["included_in_carbon_emission"] = included_carbon
                                _item["state"]["included_in_end_of_life"] = included_recycle
                                _found = True
                                break

                        if _found:
                            _engine.stage_update(chunk_name=chunk_key, data=_chunk_data)
                        else:
                            # Fallback if item was deleted
                            manager.add_material(comp_name, values_dict)

                    elif chunk_key != manager.chunk_name:
                        # Route to a different chunk via a lightweight proxy
                        class _Proxy:
                            def __init__(self, mgr, chunk):
                                self.controller = mgr.controller
                                self.chunk_name = chunk
                                self.save_current_state = mgr.save_current_state
                                self.on_refresh = lambda: None  # deferred
                                self._page_registry = {}
                                self._del_comp_btn_map = {}

                            def _get_registry(self):
                                return self.controller.engine.fetch_chunk("str_component_registry") or {}

                            def _save_registry(self, registry):
                                self.controller.engine.stage_update(
                                    chunk_name="str_component_registry", data=registry
                                )

                        proxy = _Proxy(manager, chunk_key)
                        from .widgets.manager import StructureManagerWidget as _SMW

                        _SMW.add_material(proxy, comp_name, dict(values_dict))
                    else:
                        # Suppress per-row on_refresh - do one batch refresh after
                        _orig_refresh = manager.on_refresh
                        manager.on_refresh = lambda: None
                        try:
                            manager.add_material(comp_name, dict(values_dict))
                        finally:
                            manager.on_refresh = _orig_refresh

                    _batch_seen[batch_key].add(name_key(mat_name))
                    imported += 1

                except Exception as exc:

                    failures.append(
                        f'[{comp_name}] "{mat_name}" failed - {exc}\n'
                        + traceback.format_exc(limit=3)
                    )
                    skipped += 1

    # Single batch refresh + save after all rows written
    try:
        manager.save_current_state()
        manager.on_refresh()
    except Exception as exc:
        failures.append(f"Warning: post-import refresh failed - {exc}")

    return imported, skipped, failures


# ---------------------------------------------------------------------------
# Standalone test runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":

    app = QApplication.instance() or QApplication(sys.argv)
    path, _ = QFileDialog.getOpenFileName(
        None, "Select Excel File", "", "Excel Files (*.xlsx *.xls)"
    )
    if path:
        result = parse_excel(path)
        materials = verify_schema(result["materials"])
        preview = ImportPreviewWindow(materials, metadata=result["metadata"])
        preview.showMaximized()
        preview.exec()


