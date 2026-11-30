"""
devtools/excel_formula_check.py

Find formula cells in .xlsx files whose value the Material Importer cannot
read, and fix the ones that only need recalculating.

Why: an .xlsx stores each formula with the answer Excel last calculated.
pandas / openpyxl never calculate formulas; they only read that stored
answer. A file last saved by a script (openpyxl) has formulas but no stored
answers, so every formula cell is imported as null.

  scan_folder(folder)       -> list[FileReport]   (fast: reads the sheet XML)
  recalculate_in_excel(...) -> opens each file in a hidden Excel, recalculates
                               every formula and saves it (Windows + Excel only)

Command line:
  python excel_formula_check.py <folder>            scan only
  python excel_formula_check.py <folder> --fix      scan, then recalculate
"""

from __future__ import annotations

import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree as ET

_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
_M = f"{{{_NS['m']}}}"


@dataclass
class FileReport:
    path: Path
    saved_by: str = "?"
    formulas: int = 0
    no_value: int = 0                 # formula with no stored answer -> null
    errors: int = 0                   # stored answer is #VALUE!, #REF!, ...
    no_value_example: str = ""        # "Sheet!H4  ='Other'!$E$82"
    error_example: str = ""           # "Sheet!F245  =G244+...  -> #VALUE!"
    read_error: str = ""              # file could not be read at all

    @property
    def needs_recalc(self) -> bool:
        return self.no_value > 0

    @property
    def ok(self) -> bool:
        return not (self.no_value or self.errors or self.read_error)


def _sheet_parts(z: zipfile.ZipFile):
    """Yield (sheet name, xml path inside the zip) in workbook order."""
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    for s in wb.find("m:sheets", _NS):
        t = target[s.get(f"{{{_NS['r']}}}id")].lstrip("/")
        yield s.get("name"), (t if t.startswith("xl/") else "xl/" + t)


def scan_file(path: Path) -> FileReport:
    rep = FileReport(path=path)
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "docProps/app.xml" in names:
                m = re.search(rb"<Application>(.*?)</Application>",
                              z.read("docProps/app.xml"))
                if m:
                    rep.saved_by = m.group(1).decode(errors="replace")
            for sheet, part in _sheet_parts(z):
                root = ET.fromstring(z.read(part))
                for cell in root.iter(f"{_M}c"):
                    f = cell.find("m:f", _NS)
                    v = cell.find("m:v", _NS)
                    has_value = v is not None and v.text not in (None, "")
                    if f is not None:
                        rep.formulas += 1
                        if not has_value:
                            rep.no_value += 1
                            if not rep.no_value_example:
                                rep.no_value_example = (
                                    f"{sheet}!{cell.get('r')}  ={f.text or '(shared)'}")
                    if cell.get("t") == "e" and has_value:
                        rep.errors += 1
                        if not rep.error_example:
                            ftxt = f"  ={f.text}" if f is not None and f.text else ""
                            rep.error_example = (
                                f"{sheet}!{cell.get('r')}{ftxt}  -> {v.text}")
    except Exception as exc:
        rep.read_error = f"{type(exc).__name__}: {exc}"
    return rep


def unresolved_cells(path: Path) -> list[str]:
    """
    Every cell, in every sheet, whose value cannot be trusted:
      - a formula with no stored value (file last saved by a script), or
      - a stored error value (#VALUE!, #REF!, #NAME?, #DIV/0!, #N/A, ...),
        e.g. a formula Excel could not resolve such as =abc.
    Returns lines like "CAT#Foundation!F245: #VALUE! (=G244+(G244*(5/100)))".
    """
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        for sheet, part in _sheet_parts(z):
            root = ET.fromstring(z.read(part))
            for cell in root.iter(f"{_M}c"):
                f = cell.find("m:f", _NS)
                v = cell.find("m:v", _NS)
                has_value = v is not None and v.text not in (None, "")
                ftxt = f" (={f.text})" if f is not None and f.text else ""
                if f is not None and not has_value:
                    out.append(f"{sheet}!{cell.get('r')}: formula has no stored value{ftxt}")
                elif cell.get("t") == "e" and has_value:
                    out.append(f"{sheet}!{cell.get('r')}: {v.text}{ftxt}")
    return out


def list_xlsx(folder: Path) -> list[Path]:
    """All .xlsx under folder, skipping Excel lock files (~$...)."""
    return [p for p in sorted(Path(folder).rglob("*.xlsx"))
            if not p.name.startswith("~$")]


def scan_folder(folder: Path,
                progress: Callable[[int, int, Path], None] | None = None
                ) -> list[FileReport]:
    files = list_xlsx(folder)
    out = []
    for i, p in enumerate(files, 1):
        out.append(scan_file(p))
        if progress:
            progress(i, len(files), p)
    return out


def excel_available() -> tuple[bool, str]:
    """(True, "") if a hidden Excel can be driven from Python here."""
    if sys.platform != "win32":
        return False, "Recalculating needs Microsoft Excel on Windows."
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        return False, "Recalculating needs pywin32 (pip install pywin32)."
    return True, ""


def recalculate_in_excel(files: list[Path],
                         progress: Callable[[int, int, Path, str], None] | None = None
                         ) -> tuple[int, int]:
    """
    Open each file in a hidden Excel, recalculate every formula, save, close.
    Cell contents are not changed; Excel only stores the formula answers.
    progress(i, n, path, error_or_empty) is called after each file.
    Returns (saved, failed).
    """
    import pythoncom
    import win32com.client

    ok = fail = 0
    pythoncom.CoInitialize()
    xl = win32com.client.DispatchEx("Excel.Application")   # own hidden instance
    try:
        xl.Visible = False
        xl.DisplayAlerts = False
        xl.AskToUpdateLinks = False
        for i, p in enumerate(files, 1):
            wb = None
            err = ""
            try:
                wb = xl.Workbooks.Open(str(Path(p).resolve()), UpdateLinks=0,
                                       ReadOnly=False)
                xl.CalculateFull()
                wb.Save()
                ok += 1
            except Exception as exc:
                err = str(exc)
                fail += 1
            finally:
                if wb is not None:
                    try:
                        wb.Close(SaveChanges=False)
                    except Exception:
                        pass
            if progress:
                progress(i, len(files), p, err)
    finally:
        xl.Quit()
        pythoncom.CoUninitialize()
    return ok, fail


def _main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    folder = Path(argv[0])
    reports = scan_folder(folder)
    bad = [r for r in reports if not r.ok]
    for r in bad:
        print(f"{r.path.relative_to(folder)}  [saved by: {r.saved_by}]")
        if r.read_error:
            print(f"    cannot read: {r.read_error}")
        if r.no_value:
            print(f"    {r.no_value}/{r.formulas} formulas have no stored value, "
                  f"e.g. {r.no_value_example}")
        if r.errors:
            print(f"    {r.errors} cells hold an error, e.g. {r.error_example}")
    print(f"{len(reports)} files scanned, {len(bad)} with problems.")

    if "--fix" in argv:
        todo = [r.path for r in reports if r.needs_recalc]
        can, why = excel_available()
        if not can:
            print(why)
            return 1
        print(f"Recalculating {len(todo)} files in Excel...")
        saved, failed = recalculate_in_excel(
            todo, lambda i, n, p, e: print(f"  [{i}/{n}] {'FAIL ' + e if e else 'ok'}  {p.name}"))
        print(f"{saved} saved, {failed} failed.")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
