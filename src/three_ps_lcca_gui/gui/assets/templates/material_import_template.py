"""
gui/assets/templates/material_import_template.py

The Excel template users download, fill and import on Construction Work
Data (Import button): an Instructions page, the four CAT# material sheets
with colour-coded headers (required / needed if / optional), one example
row each, Unit dropdowns, an optional Metadata sheet and a Units reference
sheet taken from units.json. No ready-made file ships with the app.

    save_template(dest)   # built fresh on every call; .xlsx or .ods, from
                          # the extension of dest; no copy is kept

    python -m three_ps_lcca_gui.gui.assets.templates.material_import_template [out.xlsx|out.ods]

Without a path the file is written to the current folder.
"""
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from three_ps_lcca_gui.gui.components.utils.unit_resolver import get_unit_info

HERE = Path(__file__).resolve().parent
GUI = HERE.parent.parent
UNITS_JSON = GUI / "components" / "utils" / "units.json"

FONT = "Arial"
REQ, IF_, OPT = "required", "needed_if", "optional"
FILL = {  # header fill, header text
    REQ: ("F8CBAD", "7F1D1D"),   # orange-red: must be filled
    IF_: ("FFE699", "6B4E00"),   # yellow: needed once a related column is filled
    OPT: ("DDEBF7", "1F3864"),   # light blue: may be left blank
}
LEVEL_TEXT = {REQ: "Required", IF_: "Needed if…", OPT: "Optional"}
thin = Side(style="thin", color="BFBFBF")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)

# (CID# header, label, level, what to enter, width)
COLUMNS = [
    ("CID#ID", "Item ID / SOR code", OPT,
     "Your own code for the item, e.g. the SOR item number (12.26). Used to spot duplicates.", 14),
    ("CID#Name", "Material name *", REQ,
     "Full name / description of the material or work item.", 46),
    ("CID#Quantity", "Quantity *", REQ,
     "Plain number greater than 0, in the unit given in Unit.", 12),
    ("CID#Unit", "Unit *", REQ,
     "Unit of the quantity: a code from the Units sheet (m, m3, kg, t, nos …). "
     "The spellings in its 'Also accepted' column work too (cum, sqm, MT, rmt …); other text "
     "is allowed but is shown as an unknown-unit warning.", 10),
    ("CID#Rate", "Rate (unit cost) *", REQ,
     "Cost of one unit, as a plain number (0 is allowed but gives a warning; no negatives).", 14),
    ("CID#Rate_Src", "Rate source", OPT,
     "Where the rate comes from, e.g. 'Andhra Pradesh SOR 2025-2026'.", 28),
    ("CID#Carbon_Emission_Factor", "Emission factor (kgCO₂e)", OPT,
     "kgCO₂e emitted per ONE carbon unit (the next column). May be negative, e.g. for "
     "wood, which stores carbon. Leave blank to skip carbon for this item.", 16),
    ("CID#Carbon_Emission_units_den", "Carbon unit (per …)", IF_,
     "Needed when an emission factor is entered. Only the 'per' unit, e.g. kg for "
     "kgCO₂e/kg. Do not type kgCO₂e here: the app adds it. To give the full unit "
     "instead, name the column CID#Carbon_Emission_units and write kgCO2e/<per unit>, "
     "e.g. kgCO2e/kg (kgCO2e only: a file with tCO2e or gCO2e is not imported).", 14),
    ("CID#Conversion_Factor", "Conversion factor", IF_,
     "Needed when Unit and Carbon unit measure different things: how many carbon units "
     "are in one unit (e.g. 1060 kg per m of pile, 2400 kg per m3 of concrete). "
     "Units of one kind (t and kg) convert by themselves: leave it blank.", 14),
    ("CID#Carbon_Emission_Src", "Emission factor source", OPT,
     "Where the emission factor comes from, e.g. IFC, ICE database.", 22),
    ("CID#Reuse_Pct", "Reuse share %", OPT,
     "End-of-life: share of the quantity reused after demolition, 0 to 100.", 12),
    ("CID#Reuse_Rate", "Reuse rate", OPT,
     "End-of-life: value of one unit reused (plain number, per the unit in Unit).", 12),
    ("CID#Scrap_Pct", "Scrap share %", OPT,
     "End-of-life: share of the quantity sold as scrap, 0 to 100. Reuse + scrap "
     "cannot be over 100; the rest is dumped.", 12),
    ("CID#Scrap_Rate", "Scrap rate", OPT,
     "End-of-life: scrap value of one unit (plain number, per the unit in Unit).", 12),
    ("CID#Dumping_Rate", "Dumping rate", OPT,
     "End-of-life: cost to dump one unit (plain number, per the unit in Unit). "
     "End-of-life is left out when every rate is blank or 0.", 12),
    ("CID#Component", "Component", OPT,
     "Group inside the sheet, e.g. Pile, Pier, Deck slab. Blank goes to 'Uncategorised'.", 18),
]
HEADERS = [c[0] for c in COLUMNS]
COL = {c[0]: get_column_letter(i + 1) for i, c in enumerate(COLUMNS)}

# one illustrative row per sheet (values are examples only)
EXAMPLES = {
    "CAT#Foundation": ["12.26", "Example material 1", 100, "m", 7501, "Example rate source",
                       0.11, "kg", 1060, "Example emission source",
                       None, None, None, None, None, "Pile"],
    "CAT#Sub-Structure": ["", "Example material 2", 50, "m3", 9000, "Example rate source",
                          0.159, "kg", 2400, "Example emission source",
                          None, None, None, None, None, "Pier"],
    "CAT#Super-Structure": ["", "Example material 3", 25, "t", 75000, "Example rate source",
                            1.99, "kg", None, "Example emission source",
                            10, 40000, 85, 30000, 500, "Deck slab"],
    "CAT#Misc": ["", "Example material 4", 20, "m", 12000, "Example rate source",
                 None, None, None, None, None, None, None, None, None, "Expansion joint"],
}


def font(**kw):
    return Font(name=FONT, **kw)


def _workbook() -> Workbook:
    """The template as an openpyxl workbook (the one source for .xlsx and .ods)."""
    # ── Units (from units.json) ──────────────────────────────────────────────
    units = json.load(open(UNITS_JSON, encoding="utf-8"))
    def aliases(code, u):
        """The other spellings the importer accepts (matched in any case), once each;
        an alias the resolver does not take (e.g. one with a space) is left out."""
        seen, out = {code.lower()}, []
        for a in u.get("aliases", []):
            if a.strip().lower() not in seen and get_unit_info(a.strip())[0] is not None:
                seen.add(a.strip().lower())
                out.append(a.strip())
        return ", ".join(out)


    unit_rows = [(code, u.get("display", code), u.get("name", ""), u.get("dimension", ""),
                  aliases(code, u))
                 for sys_ in ("_common", "metric", "imperial") for code, u in units[sys_].items()]
    n_units = len(unit_rows)


    wb = Workbook()

    # ── Instructions ─────────────────────────────────────────────────────────
    ws = wb.active
    ws.title = "Instructions"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 90
    r = 2
    ws.cell(r, 2, "3psLCCA - Material import template").font = font(bold=True, size=16)
    r += 1
    ws.cell(r, 2, "Fill in the material sheets, save, then in the app press Import "
                  "on the Construction Work Data page.").font = font(italic=True, color="595959")
    r += 2


    def heading(text):
        nonlocal r
        ws.cell(r, 2, text).font = font(bold=True, size=12)
        r += 1


    def para(text, col=2):
        nonlocal r
        c = ws.cell(r, col, text)
        c.font = font()
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
        ws.row_dimensions[r].height = 15 * max(1, len(text) // 120 + 1)
        r += 1


    heading("How to use this file")
    for i, step in enumerate([
        "Enter one material per row in the CAT# sheet it belongs to (Foundation, Sub-Structure, "
        "Super-Structure, Misc), starting from row 4.",
        "Delete the grey example row in each sheet (or untick it in the import preview).",
        "Leave rows 1 to 3 as they are: row 1 shows the colour key, row 2 a short label, and row 3 the "
        "CID# headers the app reads. Do not rename or delete the CID# headers.",
        "Type plain numbers (no units, no formulas) in number columns: Quantity, Rate, Emission factor, "
        "Conversion factor and the End-of-life shares and rates.",
        "Save as .xlsx. In 3psLCCA open Construction Work Data, press Import and pick this "
        "file. The preview lists every item with its errors and warnings before anything is imported.",
    ], 1):
        para(f"{i}.  {step}")
    r += 1

    heading("Colour key (header colours in every material sheet)")
    for lvl, desc in [
        (REQ, "Must be filled for every item, or the item cannot be imported."),
        (IF_, "Needed only when a related column is filled (see the column list below)."),
        (OPT, "May be left blank."),
    ]:
        bg, fg = FILL[lvl]
        c = ws.cell(r, 2, LEVEL_TEXT[lvl])
        c.fill, c.font, c.border = PatternFill("solid", fgColor=bg), font(bold=True, color=fg), BOX
        ws.cell(r, 3).fill = PatternFill("solid", fgColor=bg)
        ws.cell(r, 3).border = BOX
        d = ws.cell(r, 4, desc)
        d.font, d.alignment = font(), Alignment(vertical="center")
        r += 1
    r += 1

    heading("Columns")
    for j, h in enumerate(["Column (CID# header)", "Fill", "What to enter"]):
        c = ws.cell(r, 2 + j, h)
        c.font, c.fill, c.border = font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="404040"), BOX
    r += 1
    for hdr, label, lvl, what, _w in COLUMNS:
        bg, fg = FILL[lvl]
        a = ws.cell(r, 2, f"{label}\n{hdr}")
        a.font, a.alignment, a.border = font(bold=True), Alignment(wrap_text=True, vertical="top"), BOX
        b = ws.cell(r, 3, LEVEL_TEXT[lvl])
        b.font, b.fill, b.border = font(bold=True, color=fg), PatternFill("solid", fgColor=bg), BOX
        b.alignment = Alignment(vertical="top")
        d = ws.cell(r, 4, what)
        d.font, d.alignment, d.border = font(), Alignment(wrap_text=True, vertical="top"), BOX
        ws.row_dimensions[r].height = 15 * max(2, len(what) // 95 + 1)
        r += 1
    r += 1

    heading("Sheets")
    for text in [
        "CAT#Foundation, CAT#Sub-Structure, CAT#Super-Structure, CAT#Misc: the material sheets. "
        "Only sheets whose name starts with CAT# are imported.",
        "You may add your own CAT# sheet (e.g. CAT#Bearings): its items go to Misc, under a component "
        "named after the sheet ('Bearings - <component>').",
        "Metadata (optional): extra information about the file as key / value pairs; shown in the "
        "import preview.",
        "Units: the unit codes the app knows, with the other spellings it accepts for each "
        "(aliases, any letter case), for the Unit and Carbon unit columns. "
        "This sheet and this page are not imported.",
    ]:
        para("•  " + text)
    r += 1

    heading("Units in detail")
    for text in [
        "Unit and Carbon unit take a unit code from the Units sheet (the dropdown lists them), or one "
        "of the other spellings in its 'Also accepted' column. Letter case does not matter: "
        "CUM, Cum and cum are all m3.",
        "Common SOR spellings are accepted: cum (m3), sqm (m2), MT or tonne (t), RM or rmt (m), "
        "Nos. (nos), L.S. (ls). The app shows each unit by its symbol (m³, m², t …).",
        "Do not put spaces inside a unit: write sqm or sq.m, not sq m; cu.m, not cu m.",
        "Compound units are worked out from their parts: kg/m (mass per length), sqm-mm "
        "(area × thickness).",
        "Any other text is kept as typed but shown as an 'Unknown unit' warning, and the app cannot "
        "convert it: check it, or add it in the app as a custom unit first.",
        "Carbon unit uses the same units. It is the 'per' part of the emission factor only "
        "(kg for kgCO₂e/kg).",
        "Quantity is in Unit. When Unit and Carbon unit are different, Conversion factor (how many "
        "carbon units one Unit holds) must be filled, even for two units of the same kind: "
        "t and kg needs 1000. It may be blank only when both are the same unit.",
    ]:
        para("•  " + text)
    r += 1
    for j, h in enumerate(["Unit", "Type this", "Also accepted"]):
        c = ws.cell(r, 2 + j, h)
        c.font, c.fill, c.border = font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="404040"), BOX
    r += 1
    by_code = {row[0]: row for row in unit_rows}
    for code in ("m", "m2", "m3", "kg", "t", "nos", "ls", "l", "ft", "ft2", "ft3"):
        code_, shown, name, _dim, also = by_code[code]
        for j, v in enumerate([f"{name} ({shown})", code_, also or "-"]):
            c = ws.cell(r, 2 + j, v)
            c.font, c.border = font(bold=(j == 1)), BOX
            c.alignment = Alignment(wrap_text=True, vertical="top")
        r += 1
    para("The full list, imperial units included, is on the Units sheet.")
    r += 1

    heading("Carbon emission, in short")
    for text in [
        "The emission factor is always in kgCO₂e per carbon unit. Example: 0.11 in Emission factor "
        "and kg in Carbon unit means 0.11 kgCO₂e/kg.",
        "Carbon emission of an item = Quantity × Conversion factor × Emission factor. "
        "Example: 100 m × 1060 kg/m × 0.11 kgCO₂e/kg = 11,660 kgCO₂e.",
        "Write only the 'per' unit in Carbon unit (kg, m3, t …). Text such as kgCO₂e/kg or tCO₂e is "
        "shown as a warning, because it would be saved as kgCO₂e/kgCO₂e/kg.",
    ]:
        para("•  " + text)
    r += 1
    para("The example rows use illustrative values only; check rates and emission factors against "
         "your own sources.")

    # ── Material sheets ──────────────────────────────────────────────────────
    unit_list = f"=Units!$A$2:$A${n_units + 1}"
    LAST = 1000  # rows covered by the dropdowns and checks

    for sheet, example in EXAMPLES.items():
        s = wb.create_sheet(sheet)
        s.freeze_panes = "C4"
        for i, (hdr, label, lvl, what, width) in enumerate(COLUMNS, 1):
            bg, fg = FILL[lvl]
            fill = PatternFill("solid", fgColor=bg)
            key = s.cell(1, i, LEVEL_TEXT[lvl])
            key.font, key.fill, key.border = font(size=8, color=fg), fill, BOX
            key.alignment = Alignment(horizontal="center")
            lab = s.cell(2, i, label)
            lab.font, lab.fill, lab.border = font(bold=True, color=fg), fill, BOX
            lab.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
            h = s.cell(3, i, hdr)
            h.font, h.fill, h.border = font(size=8, color=fg), fill, BOX
            h.alignment = Alignment(horizontal="center")
            h.comment = Comment(what, "3psLCCA", width=300, height=110)
            s.column_dimensions[get_column_letter(i)].width = width
        s.row_dimensions[2].height = 32
        for i, v in enumerate(example, 1):
            c = s.cell(4, i, v)
            c.font = font(italic=True, color="808080")
            c.fill = PatternFill("solid", fgColor="F2F2F2")

        # dropdowns allow other text (custom units) with a warning, as the app does
        dv_unit = DataValidation(type="list", formula1=unit_list, allow_blank=True,
                                 errorStyle="warning", showErrorMessage=True,
                                 errorTitle="Unit not in the list",
                                 error="Not a code in the list. Spellings in the Units sheet's "
                                       "'Also accepted' column work too (cum, sqm, MT …); anything "
                                       "else is shown as an unknown-unit warning on import.")
        dv_unit.add(f"{COL['CID#Unit']}4:{COL['CID#Unit']}{LAST}")
        dv_unit.add(f"{COL['CID#Carbon_Emission_units_den']}4:{COL['CID#Carbon_Emission_units_den']}{LAST}")
        dv_num = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0",
                                allow_blank=True, errorStyle="stop", showErrorMessage=True,
                                errorTitle="Number needed", error="Enter a plain number, 0 or more.")
        for h in ("CID#Quantity", "CID#Rate", "CID#Carbon_Emission_Factor",
                  "CID#Conversion_Factor", "CID#Reuse_Rate", "CID#Scrap_Rate",
                  "CID#Dumping_Rate"):
            dv_num.add(f"{COL[h]}4:{COL[h]}{LAST}")
        dv_pct = DataValidation(type="decimal", operator="between", formula1="0", formula2="100",
                                allow_blank=True, errorStyle="stop", showErrorMessage=True,
                                errorTitle="0 to 100", error="A share is a number from 0 to 100.")
        for h in ("CID#Reuse_Pct", "CID#Scrap_Pct"):
            dv_pct.add(f"{COL[h]}4:{COL[h]}{LAST}")
        for dv in (dv_unit, dv_num, dv_pct):
            s.add_data_validation(dv)

    # ── Metadata (optional) ─────────────────────────────────────────────────
    m = wb.create_sheet("Metadata")
    for i, (h, w) in enumerate([("CID#Keys", 24), ("CID#Values", 40)], 1):
        c = m.cell(1, i, h)
        c.font, c.fill, c.border = font(bold=True, color=FILL[OPT][1]), PatternFill("solid", fgColor=FILL[OPT][0]), BOX
        m.column_dimensions[get_column_letter(i)].width = w
    for i, k in enumerate(["Project Name", "Prepared by", "Date", "Source"], 2):
        m.cell(i, 1, k).font = font()
        m.cell(i, 2).font = font()

    # ── Units (reference) ───────────────────────────────────────────────────
    u = wb.create_sheet("Units")
    for i, (h, w) in enumerate([("Code (type this)", 18), ("Shown as", 12), ("Name", 26),
                                ("Measures", 12), ("Also accepted (aliases)", 60)], 1):
        c = u.cell(1, i, h)
        c.font, c.fill, c.border = font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="404040"), BOX
        u.column_dimensions[get_column_letter(i)].width = w
    for rr, row in enumerate(unit_rows, 2):
        for i, v in enumerate(row, 1):
            u.cell(rr, i, v).font = font(bold=(i == 1))
    u.freeze_panes = "A2"

    wb.active = 0
    return wb


# ── Writers ──────────────────────────────────────────────────────────────

def build(out) -> Path:
    """Write the template to *out*: .ods for an .ods path, otherwise .xlsx."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = _workbook()
    if out.suffix.lower() == ".ods":
        _save_ods(wb, out)
    else:
        wb.save(out)
    return out


def _save_ods(wb: Workbook, out: Path) -> None:
    """Write *wb* as OpenDocument (odfpy, as excel_exporter does): values, fonts,
    fills, borders, wrapping, merged cells, column widths, row heights, notes
    and the dropdown / number checks. Frozen panes are not carried over."""
    from odf.office import Annotation
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.style import (ParagraphProperties, Style, TableCellProperties,
                           TableColumnProperties, TableRowProperties, TextProperties)
    from odf.table import (ContentValidation, ContentValidations, CoveredTableCell,
                           ErrorMessage, Table, TableCell, TableColumn, TableRow)
    from odf.text import P

    doc = OpenDocumentSpreadsheet()
    auto = doc.automaticstyles
    cache: dict = {}

    def named(key, family, *props):
        if key not in cache:
            st = Style(name=f"s{len(cache)}", family=family)
            for pr in props:
                st.addElement(pr)
            auto.addElement(st)
            cache[key] = st
        return cache[key]

    def cell_style(c):
        f, fill, al, b = c.font, c.fill, c.alignment, c.border
        colour = f.color.rgb[-6:] if f.color is not None and isinstance(f.color.rgb, str) else None
        bg = fill.fgColor.rgb[-6:] if fill.fill_type == "solid" and isinstance(fill.fgColor.rgb, str) else None
        line = b.left.color.rgb[-6:] if b.left is not None and b.left.style and isinstance(b.left.color.rgb, str) else None
        key = ("cell", f.name, f.b, f.i, f.sz, colour, bg, al.wrap_text, al.horizontal,
               al.vertical, line)
        if key in cache:
            return cache[key]
        tp = {"fontfamily": f.name or "Arial", "fontsize": f"{f.sz or 10}pt"}
        if f.b:
            tp["fontweight"] = "bold"
        if f.i:
            tp["fontstyle"] = "italic"
        if colour:
            tp["color"] = f"#{colour}"
        cp = {"verticalalign": {"center": "middle"}.get(al.vertical, al.vertical or "automatic")}
        if bg:
            cp["backgroundcolor"] = f"#{bg}"
        if al.wrap_text:
            cp["wrapoption"] = "wrap"
        if line:
            cp["border"] = f"0.5pt solid #{line}"
        props = [TextProperties(**tp), TableCellProperties(**cp)]
        if al.horizontal in ("center", "left", "right"):
            props.append(ParagraphProperties(textalign={"left": "start", "right": "end"}
                                             .get(al.horizontal, "center")))
        return named(key, "table-cell", *props)

    # dropdown / number checks, per sheet: {(row, col): validation name}
    validations = ContentValidations()
    checked: dict[str, dict] = {}
    for ws in wb.worksheets:
        for i, dv in enumerate(ws.data_validations.dataValidation):
            name = f"v_{ws.title.replace('#', '_').replace('-', '_')}_{i}"
            if dv.type == "list":
                ref = dv.formula1.lstrip("=").replace("!", ".").split(":")
                # OpenFormula range in brackets, end cell with its own dot:
                # [$Units.$A$2:.$A$38]; Excel drops the rule otherwise
                src = f"[${ref[0]}:.{ref[1]}]"
                cond = f"of:cell-content-is-in-list({src})"
            elif dv.operator == "between":
                # comma between the bounds; Excel drops "(0;100)"
                cond = (f"of:cell-content-is-decimal-number() and "
                        f"cell-content-is-between({dv.formula1},{dv.formula2})")
            else:
                cond = f"of:cell-content-is-decimal-number() and cell-content()>={dv.formula1}"
            cv = ContentValidation(name=name, condition=cond,
                                   allowemptycell="true" if dv.allow_blank else "false",
                                   basecelladdress=f"{ws.title}.A1")
            em = ErrorMessage(display="true", messagetype=dv.errorStyle or "stop",
                              title=dv.errorTitle or "")
            em.addElement(P(text=dv.error or ""))
            cv.addElement(em)
            validations.addElement(cv)
            for rng in dv.sqref.ranges:
                for r in range(rng.min_row, rng.max_row + 1):
                    for col in range(rng.min_col, rng.max_col + 1):
                        checked.setdefault(ws.title, {})[(r, col)] = name
    if checked:
        doc.spreadsheet.addElement(validations)

    for ws in wb.worksheets:
        table = Table(name=ws.title)
        n_cols = ws.max_column
        for col in range(1, n_cols + 1):
            w = ws.column_dimensions[get_column_letter(col)].width or 8.43
            table.addElement(TableColumn(stylename=named(
                ("col", w), "table-column",
                TableColumnProperties(columnwidth=f"{w * 0.19:.2f}cm"))))

        spans, covered = {}, set()
        for m in ws.merged_cells.ranges:
            spans[(m.min_row, m.min_col)] = (m.max_row - m.min_row + 1, m.max_col - m.min_col + 1)
            covered |= {(r, c) for r in range(m.min_row, m.max_row + 1)
                        for c in range(m.min_col, m.max_col + 1)} - {(m.min_row, m.min_col)}

        sheet_checks = checked.get(ws.title, {})
        last_row = max([ws.max_row] + [r for r, _ in sheet_checks])
        r = 1
        while r <= last_row:
            if r > ws.max_row:  # empty rows that only carry checks: one repeated row
                tr = TableRow(numberrowsrepeated=last_row - r + 1)
                for col in range(1, n_cols + 1):
                    v = sheet_checks.get((r, col))
                    tr.addElement(TableCell(contentvalidationname=v) if v else TableCell())
                table.addElement(tr)
                break
            h = ws.row_dimensions[r].height
            tr = TableRow(stylename=named(("row", h), "table-row",
                                          TableRowProperties(rowheight=f"{h}pt",
                                                             useoptimalrowheight="false"))) \
                if h else TableRow()
            for col in range(1, n_cols + 1):
                if (r, col) in covered:
                    tr.addElement(CoveredTableCell())
                    continue
                c = ws.cell(r, col)
                kw = {"stylename": cell_style(c)}
                if (r, col) in sheet_checks:
                    kw["contentvalidationname"] = sheet_checks[(r, col)]
                if (r, col) in spans:
                    kw["numberrowsspanned"], kw["numbercolumnsspanned"] = spans[(r, col)]
                v = c.value
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    tc = TableCell(valuetype="float", value=v, **kw)
                elif v not in (None, ""):
                    tc = TableCell(valuetype="string", **kw)
                else:
                    tc = TableCell(**kw)
                if c.comment is not None:
                    note = Annotation()
                    note.addElement(P(text=c.comment.text))
                    tc.addElement(note)
                if v not in (None, ""):
                    for line in str(v).split("\n"):
                        tc.addElement(P(text=line))
                tr.addElement(tc)
            table.addElement(tr)
            r += 1
        doc.spreadsheet.addElement(table)
    doc.save(str(out))


# ── Delivery ────────────────────────────────────────────────────────────

FILE_NAME = "material_import_template.xlsx"


def save_template(dest) -> Path:
    """Build the template fresh at *dest* (.xlsx or .ods, from its extension).
    No copy is kept anywhere, so there is no stored file that could be
    swapped for a tampered one."""
    return build(dest)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd() / FILE_NAME
    print("saved", build(out))
