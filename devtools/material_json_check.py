"""
devtools/material_json_check.py

Check every SOR JSON file under material_database/ for value types, and
write a summary to dev_notes/material_database_summary.md: number of
materials, how many have no carbon emission, no conversion factor, type
problems, and Excel files that have no JSON (rejected by the importer).

Types (same rules the Material Importer applies to the Excel file):
  name, unit, rate_src        text, not empty
  rate                        number >= 0
  carbon_emission             number >= 0, or null
  conversion_factor           number >  0, or null
  carbon_emission_units_den   text, or null; required when carbon_emission is set
  carbon_emission_src         text, or null; required when carbon_emission is set
  component                   non-empty text, or a list of non-empty texts
  src_id, description         text (description may be null), when present

Verification against Excel: for every JSON with its .xlsx beside it, the
material count and the number of carbon emission values must equal a count
taken straight from the .xlsx, reading formulas as text (so a formula cell
counts as a value). A mismatch means values were lost in conversion.

Command line:
  python devtools/material_json_check.py            check + write the summary
  python devtools/material_json_check.py --check    check only, exit 1 on problems
"""

from __future__ import annotations

import datetime
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DB_ROOT = (REPO / "src" / "three_ps_lcca_gui" / "gui" / "components" / "structure"
           / "registry" / "material_database")
SUMMARY_PATH = REPO / "dev_notes" / "material_database_summary.md"

REQUIRED_TEXT = ("name", "unit", "rate_src")
CARBON_DETAIL = ("carbon_emission_units_den", "carbon_emission_src")


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v \
        and v not in (float("inf"), float("-inf"))


def _is_text(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def check_item(item: dict) -> list[str]:
    """Type problems of one material entry, as short texts."""
    p: list[str] = []
    for key in REQUIRED_TEXT:
        if not _is_text(item.get(key)):
            p.append(f"{key} must be text, got {item.get(key)!r}")

    rate = item.get("rate")
    if not _is_num(rate) or rate < 0:
        p.append(f"rate must be a number >= 0, got {rate!r}")

    ce = item.get("carbon_emission")
    if ce is not None and (not _is_num(ce) or ce < 0):
        p.append(f"carbon_emission must be a number >= 0 or null, got {ce!r}")

    cf = item.get("conversion_factor")
    if cf is not None and (not _is_num(cf) or cf <= 0):
        p.append(f"conversion_factor must be a number > 0 or null, got {cf!r}")

    for key in CARBON_DETAIL:
        v = item.get(key)
        if v is not None and not _is_text(v):
            p.append(f"{key} must be text or null, got {v!r}")
        elif v is None and ce is not None:
            p.append(f"{key} is empty, but carbon_emission is set")

    comp = item.get("component")
    if isinstance(comp, list):
        if not comp or not all(_is_text(c) for c in comp):
            p.append(f"component list must hold non-empty texts, got {comp!r}")
    elif not _is_text(comp):
        p.append(f"component must be text or a list of texts, got {comp!r}")

    if "src_id" in item and not _is_text(item["src_id"]):
        p.append(f"src_id must be text, got {item['src_id']!r}")
    if "description" in item and item["description"] is not None \
            and not isinstance(item["description"], str):
        p.append(f"description must be text or null, got {item['description']!r}")
    return p


@dataclass
class FileSummary:
    path: Path
    materials: int = 0
    no_emission: int = 0
    no_conversion: int = 0
    sheets: Counter = field(default_factory=Counter)
    problems: list[str] = field(default_factory=list)   # "Sheet[i] id: text"
    read_error: str = ""
    excel_diff: list[str] | None = None   # None = not compared; [] = counts match


def check_file(path: Path) -> FileSummary:
    s = FileSummary(path=path)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        s.read_error = f"{type(exc).__name__}: {exc}"
        return s
    if not isinstance(data, list):
        s.read_error = f"top level must be a list, got {type(data).__name__}"
        return s
    for sheet in data:
        name = sheet.get("sheetName", "?") if isinstance(sheet, dict) else "?"
        items = sheet.get("data") if isinstance(sheet, dict) else None
        if not isinstance(items, list):
            s.problems.append(f"{name}: 'data' must be a list")
            continue
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                s.problems.append(f"{name}[{i}]: entry must be an object")
                continue
            s.materials += 1
            s.sheets[name] += 1
            if item.get("carbon_emission") is None:
                s.no_emission += 1
            if item.get("conversion_factor") is None:
                s.no_conversion += 1
            ref = f"{name}[{i}] {item.get('src_id', '')}".rstrip()
            s.problems += [f"{ref}: {msg}" for msg in check_item(item)]
    return s


def check_all(root: Path = DB_ROOT, compare: bool = True) -> list[FileSummary]:
    """Check every JSON; with compare, also count its .xlsx and compare."""
    out = []
    for p in sorted(Path(root).rglob("*.json")):
        s = check_file(p)
        if compare and p.with_suffix(".xlsx").exists():
            s.excel_diff = compare_with_excel(s)
        out.append(s)
    return out


@dataclass
class ExcelCount:
    """Counted straight from the .xlsx, independently of the importer.
    Formulas are read as their text, so a cell holding ='Sheet'!$E$82
    counts as having a value whatever its stored answer is."""
    materials: int = 0        # data rows with a name
    carbon: int = 0           # ... whose carbon emission cell is not empty
    error: str = ""


def count_excel(xlsx: Path) -> ExcelCount:
    from openpyxl import load_workbook

    c = ExcelCount()
    try:
        wb = load_workbook(xlsx, read_only=True, data_only=False)
    except Exception as exc:
        c.error = f"{type(exc).__name__}: {exc}"
        return c
    try:
        for ws in wb.worksheets:
            if ws.title.strip().lower() == "metadata":
                continue
            name_col = carbon_col = None
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v).strip() for v in row]
                if name_col is None:                       # still looking for headers
                    low = [v.lower() for v in cells]
                    if "cid#name" in low:
                        name_col = low.index("cid#name")
                        carbon_col = (low.index("cid#carbon_emission_factor")
                                      if "cid#carbon_emission_factor" in low else None)
                    continue
                name = cells[name_col] if name_col < len(cells) else ""
                if not name or name.lower() in ("nan", "none"):
                    continue
                c.materials += 1
                if carbon_col is not None and carbon_col < len(cells):
                    v = cells[carbon_col]
                    if v and v.lower() not in ("not_available", "nan", "none"):
                        c.carbon += 1
    finally:
        wb.close()
    return c


def compare_with_excel(s: "FileSummary") -> list[str]:
    """Differences between the JSON and a count of its .xlsx (empty = match)."""
    xlsx = s.path.with_suffix(".xlsx")
    if not xlsx.exists():
        return []
    e = count_excel(xlsx)
    if e.error:
        return [f"cannot read {xlsx.name}: {e.error}"]
    out = []
    if e.materials != s.materials:
        out.append(f"materials: Excel {e.materials}, JSON {s.materials}")
    with_carbon = s.materials - s.no_emission
    if e.carbon != with_carbon:
        out.append(f"carbon emission values: Excel {e.carbon}, JSON {with_carbon}")
    return out


def excel_without_json(root: Path = DB_ROOT) -> list[Path]:
    """Excel files whose JSON is missing (rejected by the Material Importer)."""
    return [p for p in sorted(Path(root).rglob("*.xlsx"))
            if not p.name.startswith("~$") and not p.with_suffix(".json").exists()]


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "-"


def build_summary(results: list[FileSummary], root: Path = DB_ROOT) -> str:
    total = sum(r.materials for r in results)
    no_em = sum(r.no_emission for r in results)
    no_cf = sum(r.no_conversion for r in results)
    bad = [r for r in results if r.problems or r.read_error]
    compared = [r for r in results if r.excel_diff is not None]
    mismatch = [r for r in compared if r.excel_diff]
    missing = excel_without_json(root)
    sheets = Counter()
    for r in results:
        sheets.update(r.sheets)

    L = [
        "# Material database summary",
        "",
        f"Generated by `devtools/material_json_check.py` on "
        f"{datetime.date.today().isoformat()}. Do not edit by hand.",
        "",
        "## Totals",
        "",
        "| | Count |",
        "|---|---:|",
        f"| JSON files | {len(results)} |",
        f"| Materials | {total} |",
        f"| Materials with a carbon emission factor | {total - no_em} ({_pct(total - no_em, total)}) |",
        f"| Materials without a carbon emission factor | {no_em} ({_pct(no_em, total)}) |",
        f"| Materials without a conversion factor | {no_cf} ({_pct(no_cf, total)}) |",
        f"| Files with type problems | {len(bad)} |",
        f"| Files whose counts match their Excel file | {len(compared) - len(mismatch)} of {len(compared)} |",
        f"| Excel files without JSON (rejected by the importer) | {len(missing)} |",
        "",
        "## Materials by section",
        "",
        "| Section | Materials |",
        "|---|---:|",
    ]
    L += [f"| {k} | {v} |" for k, v in sorted(sheets.items())]

    L += ["", "## Files", "",
          "Matches Excel: the material count and the number of carbon emission values "
          "equal a count taken straight from the .xlsx (formula cells counted as values).",
          "",
          "| File | Materials | No emission | No conversion factor | Type problems | Matches Excel |",
          "|---|---:|---:|---:|---:|:---:|"]
    for r in results:
        rel = r.path.relative_to(root).with_suffix("").as_posix()
        probs = "cannot read" if r.read_error else (str(len(r.problems)) if r.problems else "")
        match = "-" if r.excel_diff is None else ("yes" if not r.excel_diff else "**NO**")
        L.append(f"| {rel} | {r.materials} | {r.no_emission} ({_pct(r.no_emission, r.materials)}) "
                 f"| {r.no_conversion} | {probs} | {match} |")

    if mismatch:
        L += ["", "## Counts that do not match the Excel file", ""]
        for r in mismatch:
            L.append(f"- {r.path.relative_to(root).as_posix()}: " + "; ".join(r.excel_diff))

    if missing:
        L += ["", "## Excel files without JSON", "",
              "Rejected by the Material Importer (Batch Convert lists the failing cells):", ""]
        L += [f"- {p.relative_to(root).as_posix()}" for p in missing]

    if bad:
        L += ["", "## Type problems", ""]
        for r in bad:
            L.append(f"### {r.path.relative_to(root).as_posix()}")
            L.append("")
            if r.read_error:
                L.append(f"- cannot read: {r.read_error}")
            L += [f"- {p}" for p in r.problems[:50]]
            if len(r.problems) > 50:
                L.append(f"- ... and {len(r.problems) - 50} more")
            L.append("")
    return "\n".join(L).rstrip() + "\n"


def write_summary(root: Path = DB_ROOT, out: Path = SUMMARY_PATH) -> tuple[list[FileSummary], Path]:
    results = check_all(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_summary(results, root), encoding="utf-8")
    return results, out


def _main(argv: list[str]) -> int:
    if "--check" in argv:
        results = check_all()
    else:
        results, out = write_summary()
        print(f"Summary written to {out}")
    bad = [r for r in results if r.problems or r.read_error]
    mismatch = [r for r in results if r.excel_diff]
    total = sum(r.materials for r in results)
    print(f"{len(results)} files, {total} materials, "
          f"{sum(r.no_emission for r in results)} without emission, "
          f"{len(bad)} file(s) with type problems, "
          f"{len(mismatch)} file(s) not matching their Excel count")
    for r in bad:
        print(f"  {r.path.relative_to(DB_ROOT)}: {r.read_error or r.problems[0]}"
              f"{f' (+{len(r.problems) - 1} more)' if len(r.problems) > 1 else ''}")
    for r in mismatch:
        print(f"  {r.path.relative_to(DB_ROOT)}: " + "; ".join(r.excel_diff))
    return 1 if bad or mismatch else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
