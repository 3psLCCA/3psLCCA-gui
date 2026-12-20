"""
gui/components/structure/widgets/material_dialog.py
====================================================
MaterialDialog and its helper classes / functions.
Extracted from manager.py so it can be imported by other modules
(carbon_emission, end_of_life, etc.) without pulling in StructureManagerWidget.
"""

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QDialog,
    QLineEdit,
    QFrame,
    QLabel,
    QMessageBox,
    QCheckBox,
    QComboBox,
    QCompleter,
    QScrollArea,
    QGridLayout,
)
from PySide6.QtCore import Qt, QUrl, QStringListModel, Signal, QTimer
from PySide6.QtGui import (
    QDoubleValidator,
    QValidator,
    QDesktopServices,
    QStandardItemModel,
    QStandardItem,
)

from ...utils.definitions import (
    _CONSTRUCTION_UNITS,
    UNIT_TO_SI,
    UNIT_DIMENSION,
    SI_BASE_UNITS,
    UNIT_DISPLAY,
)
from ...utils.display_format import fmt, fmt_comma
from ...utils.unit_resolver import (
    get_custom_units,
    load_custom_units,
    _UNIT_ALIASES as _SOR_UNIT_ALIASES,
)
from ...utils.input_fields.add_material import FIELD_DEFINITIONS
from ...utils.form_builder.form_builder import _PLACEHOLDER
from ...utils.unit_resolver import (
    get_unit_info as _get_unit_info_impl, suggest_cf, kinds_to_ask, cf_for_unit, answer_for_cf,
)
from ...utils.doc_link import doc_inline, doc_label
from ...utils.common_requested_data import get_currency
from ..registry.material_catalog import list_databases
from ..registry.search_engine import MaterialSearchEngine, AdvancedSearchEngine, _component_matches

import os
import uuid as _uuid_mod

from three_ps_lcca_gui.gui.themes import get_token
from three_ps_lcca_gui.gui.theme import FS_MD, FS_MD, FS_SM

try:
    from ..registry.custom_material_db import CustomMaterialDB, CUSTOM_PREFIX
except ImportError:
    CustomMaterialDB = None
    CUSTOM_PREFIX = "custom::"

DECIMAL_PLACES_CUSTOM = 5

# ---------------------------------------------------------------------------
# Info Popup
# ---------------------------------------------------------------------------


class InfoPopup(QDialog):
    def __init__(self, field_key: str, parent=None):
        super().__init__(parent)
        defn = FIELD_DEFINITIONS.get(field_key, {})

        self.setWindowTitle(defn.get("label", field_key))
        self.setMinimumWidth(360)
        self.setMaximumWidth(460)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.resize(420, 260)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title_lbl = QLabel(f"<b>{defn.get('label', field_key)}</b>")
        title_lbl.setStyleSheet(f"font-size: {FS_MD}pt;")
        layout.addWidget(title_lbl)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        layout.addWidget(line)

        doc_slug = defn.get("doc_slug", [])
        expl = defn.get("explanation", "No description available.")
        html = expl + (" " + doc_inline(doc_slug, "Read More →") if doc_slug else "")
        expl_lbl = doc_label(html)
        expl_lbl.setStyleSheet(f"font-size: {FS_MD}pt;")
        layout.addWidget(expl_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


# ---------------------------------------------------------------------------
# Shared UI helpers
# ---------------------------------------------------------------------------




def _section_header(title: str) -> QLabel:
    lbl = QLabel(f"<b>{title}</b>")
    lbl.setStyleSheet(f"font-size: {FS_MD}pt; margin-top: 4px;")
    return lbl


def _lbl(text: str, key: str = "") -> QLabel:
    slug = FIELD_DEFINITIONS.get(key, {}).get("doc_slug", []) if key else []
    if slug:
        lbl = doc_label(f'<span style="font-weight:600;font-size:{FS_SM}pt;">{text}</span> {doc_inline(slug)}')
    else:
        lbl = QLabel(text)
        lbl.setStyleSheet(f"font-weight: 600; font-size: {FS_SM}pt;")
    return lbl


def _divider() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setFrameShadow(QFrame.Sunken)
    return f


# ---------------------------------------------------------------------------
# CustomUnitDialog
# ---------------------------------------------------------------------------


class CustomUnitDialog(QDialog):
    # (dimension label, SI base unit code, display symbol, placeholder example, note)
    _DIMS = [
        ("Mass", "kg", "kg", "e.g. 50  (1 bag = 50 kg)", "SI base: kilogram (kg)"),
        ("Length", "m", "m", "e.g. 0.3048  (1 ft = 0.3048 m)", "SI base: meter (m)"),
        (
            "Area",
            "m2",
            "m²",
            "e.g. 25.29  (1 perch = 25.29 m²)",
            "SI base: square meter (m²)",
        ),
        (
            "Volume",
            "m3",
            "m³",
            "e.g. 0.0283  (1 cft = 0.0283 m³)",
            "SI base: cubic meter (m³)",
        ),
        (
            "Count",
            "nos",
            "nos",
            "e.g. 100  (1 bundle = 100 nos)",
            "SI base: number (nos)",
        ),
    ]

    def __init__(self, parent=None, existing_symbols: list | None = None):
        super().__init__(parent)
        self._existing_symbols = {s.lower() for s in (existing_symbols or [])}

        self.setWindowTitle("Add Custom Unit")
        self.setMinimumWidth(420)
        self.setMaximumWidth(520)

        dbl = QDoubleValidator()
        dbl.setBottom(1e-12)
        dbl.setNotation(QDoubleValidator.StandardNotation)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        desc = QLabel(
            "Define a custom unit by selecting its dimension and providing "
            "its equivalent in the SI base unit."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet(f"font-size: {FS_SM}pt; color: {get_token('text_secondary')};")
        layout.addWidget(desc)

        # ── Symbol + Name ─────────────────────────────────────────────────────
        row1 = QHBoxLayout()
        row1.setSpacing(12)

        sym_col = QVBoxLayout()
        sym_col.setSpacing(3)
        sym_col.addWidget(_lbl("Symbol *"))
        self.symbol_in = QLineEdit()
        self.symbol_in.setPlaceholderText("e.g. bag, rft, perch")
        self.symbol_in.setMinimumHeight(32)
        sym_col.addWidget(self.symbol_in)
        row1.addLayout(sym_col, stretch=1)

        name_col = QVBoxLayout()
        name_col.setSpacing(3)
        name_col.addWidget(_lbl("Name (optional)"))
        self.name_in = QLineEdit()
        self.name_in.setPlaceholderText("e.g. Cement Bag")
        self.name_in.setMinimumHeight(32)
        name_col.addWidget(self.name_in)
        row1.addLayout(name_col, stretch=2)

        layout.addLayout(row1)

        # ── Dimension selector ────────────────────────────────────────────────
        layout.addWidget(_lbl("Dimension *"))
        self.dim_cb = QComboBox()
        self.dim_cb.setMinimumHeight(32)
        self.dim_cb.wheelEvent = lambda event: event.ignore()
        for dim_label, si_code, si_sym, _, _ in self._DIMS:
            self.dim_cb.addItem(f"{dim_label}  (SI base: {si_sym})", dim_label)
        layout.addWidget(self.dim_cb)

        # ── SI equivalent row ─────────────────────────────────────────────────
        layout.addWidget(_lbl("SI Equivalent *"))
        conv_row = QHBoxLayout()
        conv_row.setSpacing(8)
        self.conv_prefix_lbl = QLabel("1 unit  =")
        self.conv_prefix_lbl.setStyleSheet(f"color: {get_token('text_secondary')}; font-size: {FS_MD}pt;")
        conv_row.addWidget(self.conv_prefix_lbl)
        self.conv_in = QLineEdit()
        self.conv_in.setMinimumHeight(32)
        self.conv_in.setValidator(dbl)
        conv_row.addWidget(self.conv_in, stretch=1)
        self.si_sym_lbl = QLabel("kg")
        self.si_sym_lbl.setStyleSheet(
            f"background: {get_token('surface')}; color: {get_token('text_secondary')}; padding: 4px 8px; "
            f"border: 1px solid {get_token('surface_mid')}; border-radius: 4px; font-size: {FS_MD}pt;"
        )
        self.si_sym_lbl.setMinimumHeight(32)
        self.si_sym_lbl.setMinimumWidth(48)
        self.si_sym_lbl.setAlignment(Qt.AlignCenter)
        conv_row.addWidget(self.si_sym_lbl)
        layout.addLayout(conv_row)

        # ── Live preview ──────────────────────────────────────────────────────
        self.preview_lbl = QLabel("")
        self.preview_lbl.setStyleSheet(
            f"font-size: {FS_MD}pt; color: {get_token('success')}; background: {get_token('success', 'pressed')}; "
            f"padding: 6px 10px; border-radius: 4px;"
        )
        self.preview_lbl.setWordWrap(True)
        self.preview_lbl.setVisible(False)
        layout.addWidget(self.preview_lbl)

        # ── Note ──────────────────────────────────────────────────────────────
        self._note_lbl = QLabel("")
        self._note_lbl.setStyleSheet(f"font-size: {FS_SM}pt; color: {get_token('text_disabled')};")
        self._note_lbl.setWordWrap(True)
        layout.addWidget(self._note_lbl)

        layout.addStretch()

        # ── Buttons ───────────────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._add_btn = QPushButton("Add Unit")
        self._add_btn.setMinimumHeight(32)
        self._add_btn.clicked.connect(self._validate_and_accept)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setMinimumHeight(32)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addStretch()  # buttons on the right, like the QDialogButtonBox dialogs
        btn_row.addWidget(self._add_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

        # ── Wire signals ──────────────────────────────────────────────────────
        self.dim_cb.currentIndexChanged.connect(self._on_dim_changed)
        self.symbol_in.textChanged.connect(self._update_preview)
        self.conv_in.textChanged.connect(self._update_preview)

        self._on_dim_changed(0)  # initialise labels for Mass

    # ── Slots ─────────────────────────────────────────────────────────────────

    def _on_dim_changed(self, idx: int):
        if idx < 0 or idx >= len(self._DIMS):
            return
        _, _, si_sym, placeholder, note = self._DIMS[idx]
        self.si_sym_lbl.setText(si_sym)
        self.conv_in.setPlaceholderText(placeholder.split("(")[0].strip())
        self._note_lbl.setText(note)
        self._update_preview()

    def _update_preview(self):
        sym = self.symbol_in.text().strip()
        raw = self.conv_in.text().strip()
        idx = self.dim_cb.currentIndex()

        # Update "1 <symbol> =" prefix
        self.conv_prefix_lbl.setText(f"1 {sym}  =" if sym else "1 unit  =")

        if not sym or not raw:
            self.preview_lbl.setVisible(False)
            return

        try:
            val = float(raw)
            if val <= 0:
                raise ValueError
        except ValueError:
            self.preview_lbl.setVisible(False)
            return

        _, _, si_sym, _, _ = self._DIMS[idx]
        self.preview_lbl.setText(f"1 {sym} = {val:g} {si_sym}")
        self.preview_lbl.setVisible(True)

    # ── Validation & output ───────────────────────────────────────────────────

    def _validate_and_accept(self):
        sym = self.symbol_in.text().strip()
        if not sym:
            QMessageBox.critical(self, "Error", "Symbol is required.")
            return

        if sym.lower() in self._existing_symbols:
            QMessageBox.critical(
                self,
                "Symbol Already Exists",
                f'"{sym}" is already defined. Choose a different symbol.',
            )
            return

        raw = self.conv_in.text().strip()
        try:
            val = float(raw)
            if val <= 0:
                raise ValueError
        except ValueError:
            QMessageBox.critical(
                self, "Invalid Value", "SI equivalent must be a positive number."
            )
            return

        self.accept()

    def get_unit(self) -> dict:
        idx = self.dim_cb.currentIndex()
        dim_label, si_code, si_sym, _, _ = self._DIMS[max(idx, 0)]
        return {
            "symbol": self.symbol_in.text().strip(),
            "name": self.name_in.text().strip(),
            "dimension": dim_label,
            "to_si": float(self.conv_in.text()),
            "si_unit": si_code,
        }


# ---------------------------------------------------------------------------
# SOR / registry helpers
# ---------------------------------------------------------------------------


def _unit_sym(code: str) -> str:
    """
    Return the pretty display symbol for a unit code.
    Handles compound codes like 'm2-mm' → 'm²-mm' by prettifying each
    dash-separated part individually.
    """
    if not code:
        return "unit"

    code = code.replace(" ", "").strip()

    if code in UNIT_DISPLAY:
        return UNIT_DISPLAY[code]

    # Compound unit - prettify each part separated by '-'
    parts = code.split("-")
    if len(parts) > 1:
        return "-".join(UNIT_DISPLAY.get(p, p) for p in parts)

    return code


def _resolve_unit_code(sor_unit: str, combo: "QComboBox") -> int:
    """
    Find the combo index for sor_unit.  If no standard match is found and
    add_if_missing=True (default), the raw unit string is appended as a
    plain-text fallback item so compound units like 'sqm-mm' are preserved.
    """
    if not sor_unit:
        return -1
    idx = combo.findData(sor_unit)
    if idx >= 0:
        return idx
    lower = sor_unit.lower()
    idx = combo.findData(lower)
    if idx >= 0:
        return idx
    alias = _SOR_UNIT_ALIASES.get(lower)
    if alias:
        idx = combo.findData(alias)
        if idx >= 0:
            return idx
    # Unit not in the standard list - append it so it isn't silently dropped.
    combo.addItem(_unit_sym(sor_unit), sor_unit)
    return combo.count() - 1


def _list_sor_options(country: str = None) -> list[dict]:
    result = []
    try:
        raw = list_databases(country=country.strip() if country else None)
        for e in raw:
            if e.get("status") != "OK":
                continue
            region = e.get("region", "")
            result.append(
                {"db_key": e["db_key"], "region": region, "label": e["db_key"]}
            )
    except Exception as ex:
        print(f"[MaterialDialog] Could not list SOR options: {ex}")

    try:
        if CustomMaterialDB is not None:
            cdb = CustomMaterialDB()
            for db_name in cdb.list_db_names():
                result.append(
                    {
                        "db_key": f"{CUSTOM_PREFIX}{db_name}",
                        "region": "Custom",
                        "label": f"{db_name}  (Custom)",
                    }
                )
    except Exception as ex:
        print(f"[MaterialDialog] Could not list custom databases: {ex}")

    return result


def _list_sor_sheet_components(db_keys: list = None) -> list[tuple[str, str]]:
    """Return sorted [(component, sheetName), ...] pairs from loaded databases."""
    try:
        available = [
            e["db_key"]
            for e in list_databases()
            if e.get("status") == "OK" and (db_keys is None or e["db_key"] in db_keys)
        ]
        if not available:
            return []
        engine = MaterialSearchEngine(db_keys=db_keys)
        return engine.list_sheet_components()
    except Exception:
        return []


_REQUIRED_ITEM_KEYS = (
    "name",
    "unit",
    "rate",
    "rate_src",
    "carbon_emission",
    "carbon_emission_units_den",
    "conversion_factor",
    "carbon_emission_src",
)
_ITEM_DEFAULTS = {
    "rate": None,
    "rate_src": None,
    "carbon_emission": None,
    "carbon_emission_units_den": None,
    "conversion_factor": None,
    "carbon_emission_src": None,
}


def _validate_item(item: dict) -> bool:
    """
    Ensure item has all required schema keys, filling optional ones with
    'not_available' defaults rather than dropping the item entirely.
    Returns False only if the truly essential keys (name, unit) are missing.
    """
    if not item.get("name") or not item.get("unit"):
        return False
    for key, default in _ITEM_DEFAULTS.items():
        item.setdefault(key, default)
    return True


def _num(value):
    """A number from a field's text (or a number); None when blank or not a number."""
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# End-of-life routes of a material after demolition: (key, label).
# Each route has a share of the quantity (%) and a rate per unit; dumping
# takes the rest of the quantity, so its share is never saved.
EOL_ROUTES = (("reuse", "Reuse"), ("scrap", "Scrap"), ("dumping", "Dumping"))
# Saved value keys, and the matching Excel column keys, in the same order
_EOL_VALUE_KEYS = ("reuse_percentage", "reuse_rate", "scrap_percentage", "scrap_rate", "dumping_rate")
_EXCEL_EOL_KEYS = ("reuse_pct", "reuse_rate", "scrap_pct", "scrap_rate", "dumping_rate")


class _ShareValidator(QDoubleValidator):
    """A share (%) from 0 to top; a value above top cannot be typed at all
    (QDoubleValidator alone lets some of them through as Intermediate)."""

    def validate(self, text, pos):
        state, text, pos = super().validate(text, pos)
        value = _num(text)
        if state != QValidator.Invalid and value is not None and value > self.top():
            return QValidator.Invalid, text, pos
        return state, text, pos


def eol_shares(reuse_pct, scrap_pct) -> dict:
    """{route: share %}; dumping = 100 - reuse - scrap (below 0 when they add up to over 100).
    Rounded to the decimals a share can have, so 12.3 + 87.7 leaves 0, not -1e-14."""
    reuse, scrap = _num(reuse_pct) or 0.0, _num(scrap_pct) or 0.0
    return {"reuse": reuse, "scrap": scrap,
            "dumping": round(100.0 - reuse - scrap, DECIMAL_PLACES_CUSTOM) + 0.0}  # + 0.0: no "-0"


def name_key(name) -> str:
    """A material name as duplicate checks compare it: case and spacing
    ignored ("  Abc   def " is "abc def"); the saved name is not changed."""
    return " ".join(str(name or "").split()).lower()


def _cf_text(value: float) -> str:
    """A worked-out conversion factor as field text: float noise rounded off
    (1000.9999999999999 -> 1001) and never in e-notation (7e-05 -> 0.00007)."""
    return f"{float(f'{value:.12g}'):.12f}".rstrip("0").rstrip(".")


def _field_text(value) -> str:
    """A stored value as field text, in full: 0 stays "0", 12.345 is not rounded."""
    if value is None:
        return ""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value).strip()


CF_REQUIRED_MSG = ("Conversion factor is required when the material unit "
                   "and the carbon unit differ.")

# What one Conversion Factors row asks, by (material kind, asked kind):
# (hint shown beside the row, placeholder). {mat} is the material unit.
_CF_HINTS = {
    ("Volume", "Mass"): ("density", "e.g. 2400"),
    ("Area", "Mass"): ("weight of 1 {mat}", "e.g. 115"),
    ("Length", "Mass"): ("weight of 1 {mat}", "e.g. 46.1"),
    ("Count", "Mass"): ("weight of 1 {mat}", "e.g. 25"),
    ("Mass", "Volume"): ("1 ÷ density", "e.g. 0.000417"),
    ("Area", "Volume"): ("thickness", "e.g. 0.05"),
    ("Length", "Volume"): ("cross-section area", "e.g. 0.02"),
    ("Count", "Volume"): ("volume of 1 {mat}", "e.g. 0.1"),
    ("Volume", "Area"): ("1 ÷ thickness", "e.g. 20"),
    ("Length", "Area"): ("width", "e.g. 0.3"),
    ("Count", "Area"): ("area of 1 {mat}", "e.g. 0.5"),
    ("Area", "Length"): ("length per {mat}", "e.g. 1"),
    ("Count", "Length"): ("length of 1 {mat}", "e.g. 6"),
}


def check_material(
    name, unit, quantity, rate, carbon_on, carbon_den, emission, conversion,
    eol_on, reuse_pct, reuse_rate, scrap_pct, scrap_rate, dumping_rate,
) -> list[tuple[str, str, str, str | None]]:
    """The Add Material rules, in the order the dialog asks them.

    Each problem is (level, title, message, turns_off):
      "error"   - cannot be saved
      "warning" - saved only if the user continues; *turns_off* names the
                  section ("carbon" / "eol") that is then left out
    Shared by MaterialDialog and the Excel import, so both check the same.
    """
    problems = []
    if not str(name or "").strip():
        problems.append(("error", "Validation Error", "Material Name is required.", None))
    if not str(unit or "").strip():
        problems.append(("error", "Validation Error", "Please select a unit.", None))
    if (_num(quantity) or 0) <= 0:
        problems.append(("error", "Validation Error", "Quantity must be greater than zero.", None))

    if str(rate if rate is not None else "").strip() == "":
        problems.append(("error", "Validation Error", "Rate (unit cost) is required.", None))
    else:
        rate_val = _num(rate) or 0
        if rate_val < 0:
            problems.append(("error", "Validation Error", "Rate cannot be negative.", None))
        elif rate_val == 0:
            problems.append(("warning", "Rate",
                             "Rate (unit cost) is 0 - this material will contribute no cost.", None))

    if carbon_on:
        if not str(carbon_den or "").strip():
            problems.append(("error", "Validation Error",
                             "Please select a unit for the emission factor denominator.", None))
        ef, cf = _num(emission), _num(conversion)
        if ef is None or ef <= 0:
            problems.append(("warning", "Emission Factor",
                             "Emission factor is 0 or blank - carbon cost will be skipped.", "carbon"))
        elif cf is None or cf <= 0:
            if suggest_cf(unit or "", carbon_den or "") != 1.0:
                # different units cannot be compared without a factor
                problems.append(("error", "Validation Error", CF_REQUIRED_MSG, None))
            else:
                problems.append(("warning", "Conversion Factor",
                                 "Conversion factor is 0 or blank - carbon cost will be skipped.", "carbon"))
        else:
            _, mat_dim = _get_unit_info_impl(unit or "")
            _, den_dim = _get_unit_info_impl(carbon_den or "")
            if mat_dim != den_dim and abs(cf - 1.0) < 1e-6:
                problems.append(("warning", "Check Conversion Factor",
                                 f"Unit mismatch: material is {mat_dim}, carbon unit is {den_dim}.\n"
                                 "Conversion factor is 1.0 - is this correct?", None))

    if eol_on:
        rates = {"reuse": _num(reuse_rate), "scrap": _num(scrap_rate), "dumping": _num(dumping_rate)}
        entered = [_num(reuse_pct), _num(scrap_pct), *rates.values()]
        shares = eol_shares(reuse_pct, scrap_pct)
        if any(x is not None and x < 0 for x in entered):
            problems.append(("error", "Validation Error",
                             "End-of-life shares and rates cannot be negative.", None))
        elif shares["dumping"] < 0:
            problems.append(("error", "Validation Error",
                             "Reuse and scrap shares add up to more than 100%.", None))
        elif all((r or 0) <= 0 for r in rates.values()):
            problems.append(("warning", "End-of-life",
                             "All end-of-life rates are zero or blank - end-of-life will be excluded.", "eol"))
        else:
            for key, label in EOL_ROUTES:
                if shares[key] > 0 and (rates[key] or 0) <= 0:
                    problems.append(("warning", "End-of-life",
                                     f"{label} share is {shares[key]:g}% but its rate is zero or blank - "
                                     f"{label.lower()} adds nothing.", None))
    return problems


def build_excel_snapshot(values_dict: dict) -> dict:
    """
    Build a complete snapshot from an Excel-imported values_dict.
    Captures all parsed fields to ensure 100% data parity for audit logs.
    Blank strings are normalized to None so db_original stays consistent
    with the values dict.
    """
    snapshot = {}
    for k, v in values_dict.items():
        if k.startswith("_"):
            continue
        snapshot[k] = None if (isinstance(v, str) and v.strip() == "") else v
    snapshot["action"] = "excel"
    return snapshot


def convert_sor_item_to_material(dict_b: dict) -> dict:
    """
    Convert a raw SOR/database item (dict_b) into a fully structured material
    entry ready for storage.  The returned dict follows the canonical
    {id, values, meta, state} schema.

    Consumed by the dialog autofill pipeline (future step).
    """
    def _valid(val):
        return val not in (None, "", 0, 0.0)

    carbon_eligible = all(
        _valid(dict_b.get(k))
        for k in ("carbon_emission", "carbon_emission_units_den", "conversion_factor")
    )

    raw_key = dict_b.get("db_key") or ""
    is_custom = raw_key.startswith("custom::")
    source = "custom_db" if is_custom else "db"
    source_db_key = raw_key.removeprefix("custom::")

    values = {
        "material_name": dict_b.get("name", ""),
        "quantity": None,
        "unit": dict_b.get("unit"),
        "unit_to_si": 1.0,
        "rate": dict_b.get("rate") if _valid(dict_b.get("rate")) else None,
        "rate_source": dict_b.get("rate_src", "") if _valid(dict_b.get("rate_src")) else "",
        # flat DB keys -> nested carbon_emissions group; None when carbon is off
        "carbon_emissions": {
            "value": dict_b.get("carbon_emission"),
            "unit": dict_b.get("carbon_emission_units_den"),
            "cf": dict_b.get("conversion_factor"),
            "src": dict_b.get("carbon_emission_src") if _valid(dict_b.get("carbon_emission_src")) else None,
        } if carbon_eligible else None,
        "reuse_percentage": None,
        "reuse_rate": None,
        "scrap_percentage": None,
        "scrap_rate": None,
        "dumping_rate": None,
    }
    state = {
        "in_trash": False,
        "included_in_carbon_emission": carbon_eligible,
        "included_in_end_of_life": False,
        "allow_edit_checked": False,
    }
    db_original = {
        **dict_b,
        "action": "custom_db" if is_custom else "internal_db",
        "db_key": raw_key,
    }
    return {
        "id": str(_uuid_mod.uuid4()),
        "values": values,
        "meta": {
            "source": source,
            "source_db_key": source_db_key,
            "db_original": db_original,
            "defaults": {"values": dict(values), "state": dict(state)},
        },
        "state": state,
    }


def _load_material_suggestions(db_keys: list = None, comp_name: str = None, sheet_name: str = None) -> dict:
    if db_keys is not None:
        regular_keys = [k for k in db_keys if not k.startswith("custom::")]
        custom_names = [
            k[len("custom::") :] for k in db_keys if k.startswith("custom::")
        ]
        load_all_custom = False
    else:
        regular_keys = None
        custom_names = []
        load_all_custom = True

    result = {}
    comp_lower = comp_name.strip().lower() if comp_name else None

    skip_regular = db_keys is not None and not regular_keys
    if not skip_regular:
        try:
            _available = [
                e["db_key"]
                for e in list_databases()
                if e.get("status") == "OK"
                and (regular_keys is None or e["db_key"] in regular_keys)
            ]
            if not _available:
                skip_regular = True
        except Exception:
            skip_regular = True

    if not skip_regular:
        try:
            engine = MaterialSearchEngine(db_keys=regular_keys)

            if comp_lower:
                for item in engine._iter_items(category=sheet_name, component=comp_lower):
                    if not _validate_item(item):
                        print(
                            f"[MaterialDialog] Skipping item with missing schema keys: {item.get('name', '<unnamed>')}"
                        )
                        continue
                    name = item.get("name", "").strip()
                    if name:
                        result[name] = item
                if not result:
                    for item in engine._iter_items():
                        if not _validate_item(item):
                            continue
                        name = item.get("name", "").strip()
                        if name:
                            result[name] = item
            else:
                for item in engine._iter_items(category=sheet_name):
                    if not _validate_item(item):
                        print(
                            f"[MaterialDialog] Skipping item with missing schema keys: {item.get('name', '<unnamed>')}"
                        )
                        continue
                    name = item.get("name", "").strip()
                    if name:
                        result[name] = item
        except Exception as e:
            print(f"[MaterialDialog] Could not load material suggestions: {e}")

    if load_all_custom or custom_names:
        try:
            cdb = CustomMaterialDB()
            names_to_load = cdb.list_db_names() if load_all_custom else custom_names
            for db_name in names_to_load:
                for item in cdb.get_items(db_name):
                    if not _validate_item(item):
                        print(
                            f"[MaterialDialog] Skipping custom item with missing schema keys: {item.get('name', '<unnamed>')}"
                        )
                        continue
                    name = item.get("name", "").strip()
                    if not name:
                        continue
                    if comp_lower:
                        if not _component_matches(item.get("component"), comp_lower):
                            continue
                    result[name] = item
        except Exception as e:
            print(f"[MaterialDialog] Could not load custom material suggestions: {e}")

    return result


# ---------------------------------------------------------------------------
# _SaveToCustomDBDialog
# ---------------------------------------------------------------------------


class _SaveToCustomDBDialog(QDialog):
    def __init__(self, existing_db_names: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save to Custom Database")
        self.setMinimumWidth(360)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 16, 20, 16)

        layout.addWidget(
            QLabel(
                "Select an existing database or type a new name\n"
                "(e.g. biharSOR-2026, MyMaterials):"
            )
        )

        self.db_combo = QComboBox()
        self.db_combo.setEditable(True)
        self.db_combo.setMinimumHeight(32)
        self.db_combo.addItems(existing_db_names)
        self.db_combo.setCurrentIndex(-1)
        if self.db_combo.lineEdit():
            self.db_combo.lineEdit().setPlaceholderText("e.g. biharSOR-2026")
        layout.addWidget(self.db_combo)

        btn_row = QHBoxLayout()
        save_btn = QPushButton("Save")
        save_btn.setDefault(True)
        save_btn.setMinimumHeight(32)
        save_btn.clicked.connect(self._on_save)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setMinimumHeight(32)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(save_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

    def _on_save(self):
        if not self.selected_name():
            QMessageBox.warning(self, "Missing Name", "Enter a database name to continue.")
            return
        self.accept()

    def selected_name(self) -> str:
        return self.db_combo.currentText().strip()


# ---------------------------------------------------------------------------
# MaterialDialog
# ---------------------------------------------------------------------------


class MaterialDialog(QDialog):
    _CUSTOM_CODE = "__custom__"
    _NO_SUGGESTIONS_CODE = "__no_suggestions__"

    material_added = Signal(dict)

    def __init__(
        self,
        comp_name: str,
        parent=None,
        data: dict = None,
        emissions_only: bool = False,
        end_of_life_only: bool = False,
        country: str = None,
        sor_db_key: str = None,
        search_cat: dict = None,
        show_sor_info: bool = True,  # False: no "Suggestions from" row (Excel import)
    ):
        super().__init__(parent)
        self.is_edit = data is not None
        self.emissions_only = emissions_only
        self.end_of_life_only = end_of_life_only
        self._comp_name = comp_name
        self._search_cat = search_cat  # {"component": ..., "sheet": ...} or None
        self._sor_item = None
        self._sor_filled_name = None  # name that triggered the last autofill
        self._sor_filling = False
        self._pre_allow_edit_source = None  # saved when "Allow editing" is checked
        self._sor_carbon_available = True  # False when SOR has no carbon data
        self._db_original = {}  # immutable snapshot of DB values at suggestion time

        mat_name = (
            data.get("values", {}).get("material_name", "") if data else ""
        ) or comp_name
        if end_of_life_only:
            self.setWindowTitle(f"Edit End-of-life - {mat_name}")
        elif emissions_only:
            self.setWindowTitle(f"Edit Emission Data - {mat_name}")
        elif self.is_edit:
            self.setWindowTitle(f"Edit Material - {comp_name}")
        else:
            self.setWindowTitle(f"Add Material - {comp_name}")
        self.setMinimumWidth(680)
        self.resize(720, 640)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        v = data.get("values", {}) if self.is_edit else {}
        s = data.get("state", {}) if self.is_edit else {}
        # The snapshot saved when this material was first added. Its "action"
        # (internal_db, custom_db, excel) is where the material came from;
        # no snapshot means it was typed in by hand.
        _meta = data.get("meta", {}) if data else {}
        self._meta = _meta
        self._db_original = _meta.get("db_original") or {}
        _origin = self._db_original.get("action", "")

        dbl = QDoubleValidator()
        dbl.setBottom(0.0)
        dbl.setNotation(QDoubleValidator.StandardNotation)
        dbl.setDecimals(DECIMAL_PLACES_CUSTOM)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)

        inner = QWidget()
        root = QVBoxLayout(inner)
        root.setContentsMargins(20, 16, 20, 12)
        root.setSpacing(10)
        scroll.setWidget(inner)
        self._scroll = scroll
        outer.addWidget(scroll)

        # SOR database is selected project-wide (General Info → Project Settings).
        self.sor_cb = None
        self._sor_db_key = (sor_db_key or "").strip()

        # ── Active SOR info label ─────────────────────────────────────────
        if show_sor_info and not (emissions_only or end_of_life_only):
            sor_info_row = QHBoxLayout()
            sor_info_row.setContentsMargins(0, 0, 0, 0)
            sor_info_row.setSpacing(4)
            sor_info_row.addWidget(QLabel("Suggestions from:"))

            if not self._sor_db_key:
                # Not configured at all
                _sor_text  = "─  not set  (configure in Project Settings)"
                _sor_style = (
                    f"font-size: {FS_SM}pt; color: {get_token('text_secondary')};"
                    f" font-style: italic;"
                )
            else:
                # Check if the key actually exists in the registry / custom DB
                _is_custom = self._sor_db_key.startswith("custom::")
                if _is_custom:
                    try:
                        _cdb_name = self._sor_db_key[len("custom::"):]
                        _db_valid = (
                            CustomMaterialDB is not None
                            and _cdb_name in CustomMaterialDB().list_db_names()
                        )
                    except Exception:
                        _db_valid = False
                else:
                    try:
                        _db_valid = any(
                            e.get("db_key") == self._sor_db_key
                            and e.get("status") == "OK"
                            for e in list_databases()
                        )
                    except Exception:
                        _db_valid = False

                if _db_valid:
                    _sor_text  = self._sor_db_key
                    _sor_style = (
                        f"font-size: {FS_SM}pt; color: {get_token('text_secondary')};"
                        f" font-style: italic;"
                    )
                else:
                    _sor_text  = f"⚠  \"{self._sor_db_key}\"  —  database not found"
                    _sor_style = (
                        f"font-size: {FS_SM}pt; color: {get_token('danger')};"
                        f" font-weight: 600;"
                    )

            sor_val_lbl = QLabel(_sor_text)
            sor_val_lbl.setStyleSheet(_sor_style)
            sor_val_lbl.setWordWrap(True)
            sor_info_row.addWidget(sor_val_lbl, stretch=1)
            root.addLayout(sor_info_row)

        # ── Sub-category filter ───────────────────────────────────────────
        self.type_filter_cb = None
        if self._sor_db_key and not (emissions_only or end_of_life_only):
            sub_row = QHBoxLayout()
            sub_row.setContentsMargins(0, 0, 0, 0)
            sub_row.setSpacing(8)
            sub_lbl = QLabel("Search Category:")
            sub_lbl.setStyleSheet(f"font-size: {FS_SM}pt; color: {get_token('text_secondary')};")
            sub_row.addWidget(sub_lbl)
            self.type_filter_cb = QComboBox()
            self.type_filter_cb.setMinimumHeight(26)
            self.type_filter_cb.wheelEvent = lambda event: event.ignore()
            sub_row.addWidget(self.type_filter_cb, stretch=1)
            root.addLayout(sub_row)
            self._populate_type_filter(search_cat=self._search_cat or {"component": comp_name})
            self.type_filter_cb.currentIndexChanged.connect(
                self._on_type_filter_changed
            )

        # ── Material Name (Always visible) ────────────────────────────────
        root.addWidget(_lbl("Material Name *", "material_name"))
        self.name_in = QLineEdit(v.get("material_name", ""))
        self.name_in.setPlaceholderText(
            "e.g. Ready-mix Concrete M25  (Type ? to browse all)"
        )
        self.name_in.setMinimumHeight(32)
        root.addWidget(self.name_in)

        # ── Item ID (Always visible) ──────────────────────────────────────
        root.addWidget(_lbl("Item ID / SOR Code"))
        _id_val = v.get("src_id") or _meta.get("db_original", {}).get("src_id", "")
        self.id_in = QLineEdit(str(_id_val) if _id_val else "")
        self.id_in.setPlaceholderText("e.g. 12.01 (Leave blank for manual)")
        self.id_in.setMinimumHeight(32)
        root.addWidget(self.id_in)

        # ── Completer ─────────────────────────────────────────────────────
        self._suggestions = {}
        self._active_completer = None
        self._skip_suggestions = False
        self._ui_ready = False
        self._user_edited_snapshot = {}  # saved when user unchecks "Allow editing"
        self._reload_suggestions()
        self.name_in.textEdited.connect(self._on_name_search_changed)
        if self.sor_cb:
            self.sor_cb.currentIndexChanged.connect(self._on_sor_changed)

        self._skip_btn = None

        # ── Allow-edit checkbox ───────────────────────────────────────────
        self._allow_edit_chk = QCheckBox("Allow editing DB-filled values")
        self._allow_edit_chk.setEnabled(False)
        self._allow_edit_chk.toggled.connect(self._on_allow_edit_toggled)
        root.addWidget(self._allow_edit_chk)

        # ── Quantity + Unit ───────────────────────────────────────────────
        qty_unit_row = QHBoxLayout()
        qty_unit_row.setSpacing(12)

        qty_col = QVBoxLayout()
        qty_col.setSpacing(3)
        qty_col.addWidget(_lbl("Quantity *", "quantity"))
        self.qty_in = QLineEdit(_field_text(v.get("quantity")))
        self.qty_in.setPlaceholderText("e.g. 100")
        self.qty_in.setMinimumHeight(32)
        self.qty_in.setValidator(dbl)
        qty_col.addWidget(self.qty_in)
        qty_unit_row.addLayout(qty_col, stretch=1)

        unit_col = QVBoxLayout()
        unit_col.setSpacing(3)
        unit_col.addWidget(_lbl("Unit *", "unit"))
        current_unit = v.get("unit", _PLACEHOLDER)
        self.unit_in = self._build_unit_dropdown(current_unit, None)
        self.unit_in.wheelEvent = lambda event: event.ignore()
        self.unit_in.currentIndexChanged.connect(self._on_unit_combobox_changed)
        unit_col.addWidget(self.unit_in)
        qty_unit_row.addLayout(unit_col, stretch=2)

        root.addLayout(qty_unit_row)

        # ── Rate + Rate Source ────────────────────────────────────────────
        rate_row = QHBoxLayout()
        rate_row.setSpacing(12)

        rate_col = QVBoxLayout()
        rate_col.setSpacing(3)
        rate_col.addWidget(_lbl("Rate (Unit Cost) *", "rate"))
        self.rate_in = QLineEdit(_field_text(v.get("rate")))
        self.rate_in.setPlaceholderText("e.g. 4500")
        self.rate_in.setMinimumHeight(32)
        self.rate_in.setValidator(dbl)
        rate_col.addWidget(self.rate_in)
        rate_row.addLayout(rate_col, stretch=1)

        src_col = QVBoxLayout()
        src_col.setSpacing(3)
        src_col.addWidget(_lbl("Rate Source", "rate_source"))
        # Store original source so it can be restored when "Allow editing" is unchecked
        self._original_source = v.get("rate_source", "")
        self.src_in = QLineEdit(self._original_source)
        self.src_in.setPlaceholderText("e.g. DSR 2023, Market Rate")
        self.src_in.setMinimumHeight(32)
        src_col.addWidget(self.src_in)
        rate_row.addLayout(src_col, stretch=2)

        root.addLayout(rate_row)

        # ── Carbon Emission ───────────────────────────────────────────────
        root.addWidget(_divider())

        carbon_hdr = QHBoxLayout()
        carbon_title = QLabel("Carbon Emission Factor")
        carbon_title.setStyleSheet(f"font-weight: 600; font-size: {FS_MD}pt;")
        carbon_hdr.addWidget(carbon_title)
        carbon_hdr.addStretch()
        self.carbon_chk = QCheckBox("Include")

        # Authoritative check: DB/excel source with no carbon data disables the checkbox,
        # BUT only when allow_edit is not already enabled (user may have unlocked it).
        _is_db_source = _origin in ("internal_db", "excel")
        c = v.get("carbon_emissions") or {}  # nested carbon_emissions group: value, unit, cf, src
        _values_carbon = c.get("value")
        _allow_edit_saved = s.get("allow_edit_checked", False)
        _db_has_no_carbon = _is_db_source and _values_carbon in MaterialDialog._DB_NA and not _allow_edit_saved

        _carbon_state = s.get("included_in_carbon_emission", True)
        if _db_has_no_carbon:
            self.carbon_chk.setChecked(False)
            self.carbon_chk.setEnabled(False)
            self._sor_carbon_available = False
        elif _carbon_state is None:
            self.carbon_chk.setChecked(False)
            self.carbon_chk.setEnabled(False)
            self._sor_carbon_available = False
        else:
            self.carbon_chk.setChecked(bool(_carbon_state))
        carbon_hdr.addWidget(self.carbon_chk)
        root.addLayout(carbon_hdr)

        self.carbon_container = QWidget()
        cl = QVBoxLayout(self.carbon_container)
        cl.setContentsMargins(0, 4, 0, 0)
        cl.setSpacing(8)

        ef_row = QHBoxLayout()
        ef_row.setSpacing(12)

        ef_col = QVBoxLayout()
        ef_col.setSpacing(3)
        ef_col.addWidget(_lbl("Emission (kgCO₂e)", "carbon_emissions.value"))
        self.carbon_em_in = QLineEdit(_field_text(c.get("value")))
        self.carbon_em_in.setPlaceholderText("e.g. 0.179")
        self.carbon_em_in.setMinimumHeight(32)
        self.carbon_em_in.setValidator(dbl)
        ef_col.addWidget(self.carbon_em_in)
        ef_row.addLayout(ef_col, stretch=1)

        denom_col = QVBoxLayout()
        denom_col.setSpacing(3)
        denom_col.addWidget(_lbl("Per Unit", "carbon_emissions.unit"))
        self.carbon_denom_cb = QComboBox()
        self.carbon_denom_cb.setMinimumHeight(32)
        self.carbon_denom_cb.wheelEvent = lambda event: event.ignore()
        self.carbon_denom_cb.setModel(self._build_full_unit_model())

        saved_denom = c.get("unit") or ""
        if saved_denom:
            didx = _resolve_unit_code(saved_denom, self.carbon_denom_cb)
            if didx >= 0:
                self.carbon_denom_cb.setCurrentIndex(didx)
        elif self._sor_carbon_available:
            didx = self.carbon_denom_cb.findData(current_unit)
            if didx >= 0:
                self.carbon_denom_cb.setCurrentIndex(didx)

        denom_col.addWidget(self.carbon_denom_cb)
        ef_row.addLayout(denom_col, stretch=1)


        src_col = QVBoxLayout()
        src_col.setSpacing(3)
        src_col.addWidget(_lbl("Source", "carbon_emissions.src"))
        self._original_carbon_src = c.get("src") or ""
        self.carbon_src_in = QLineEdit(self._original_carbon_src)
        self.carbon_src_in.setPlaceholderText("e.g. ICE v3.0, IPCC")
        self.carbon_src_in.setMinimumHeight(32)
        src_col.addWidget(self.carbon_src_in)
        ef_row.addLayout(src_col, stretch=1)

        cl.addLayout(ef_row)

        # Conversion factors live in their own section (after End-of-life), one
        # answer per kind of unit: {kind: text}. Carbon's cf is worked out from them.
        self._cf_answers = {}
        if c.get("cf") is not None and c.get("unit"):
            _ans = answer_for_cf(current_unit, c["unit"], c["cf"])
            if _ans and _ans[1] is not None:
                self._cf_answers[_ans[0]] = _cf_text(_ans[1])

        self.formula_lbl = QLabel("")
        self.formula_lbl.setWordWrap(True)
        self.formula_lbl.setStyleSheet(f"font-size: {FS_SM}pt; color: {get_token('text_secondary')};")
        self.formula_lbl.setVisible(False)
        cl.addWidget(self.formula_lbl)

        root.addWidget(self.carbon_container)

        # ── End-of-life ───────────────────────────────────────────────────
        root.addWidget(_divider())

        eol_hdr = QHBoxLayout()
        eol_title = QLabel("End-of-life")
        eol_title.setStyleSheet(f"font-weight: 600; font-size: {FS_MD}pt;")
        eol_hdr.addWidget(eol_title)
        eol_hdr.addStretch()
        self.eol_chk = QCheckBox("Include")
        self.eol_chk.setChecked(s.get("included_in_end_of_life", False))
        eol_hdr.addWidget(self.eol_chk)
        root.addLayout(eol_hdr)

        # One row per route: share of the quantity (%) and rate per unit, as
        # Rate / Rate Source. Dumping's share is the rest, so it is shown, not entered.
        self.eol_container = QWidget()
        el = QVBoxLayout(self.eol_container)
        el.setContentsMargins(0, 4, 0, 0)
        el.setSpacing(10)

        # reuse + scrap can't pass 100: each share's top is 100 - the other's
        def _share_validator():
            sv = _ShareValidator(0.0, 100.0, DECIMAL_PLACES_CUSTOM, self)
            sv.setNotation(QDoubleValidator.StandardNotation)
            return sv

        def _eol_input(value, placeholder, validator):
            w = QLineEdit(_field_text(value))
            w.setPlaceholderText(placeholder)
            w.setMinimumHeight(32)
            if validator is not None:
                w.setValidator(validator)
            return w

        self.reuse_pct_in = _eol_input(v.get("reuse_percentage"), "e.g. 20", _share_validator())
        self.reuse_rate_in = _eol_input(v.get("reuse_rate"), "e.g. 2000", dbl)
        self.scrap_pct_in = _eol_input(v.get("scrap_percentage"), "e.g. 70", _share_validator())
        self.scrap_rate_in = _eol_input(v.get("scrap_rate"), "e.g. 50", dbl)
        self.dumping_pct_in = _eol_input(None, "", None)
        self.dumping_pct_in.setEnabled(False)
        self.dumping_pct_in.setToolTip("100 - reuse - scrap")
        self.dumping_rate_in = _eol_input(v.get("dumping_rate"), "e.g. 300", dbl)

        self._eol_rate_lbls = []  # (label widget, route label): text set with the currency and unit
        self._eol_unit_cbs = []   # per unit, per route: the unit its rate is quoted per
        self._eol_unit_last = {}  # {combo: its last real unit}, for a cancelled "Custom…"
        for (key, label), pct_in, rate_in in zip(
            EOL_ROUTES,
            (self.reuse_pct_in, self.scrap_pct_in, self.dumping_pct_in),
            (self.reuse_rate_in, self.scrap_rate_in, self.dumping_rate_in),
        ):
            row = QHBoxLayout()
            row.setSpacing(12)
            pct_col = QVBoxLayout()
            pct_col.setSpacing(3)
            share_text = "Dumping Share (%) – rest" if key == "dumping" else f"{label} Share (%)"
            pct_col.addWidget(_lbl(share_text, f"{key}.percentage"))
            pct_col.addWidget(pct_in)
            row.addLayout(pct_col, stretch=1)
            # the unit the rate is quoted per comes before the rate, so the
            # rate's label already names it while the rate is typed
            basis_col = QVBoxLayout()
            basis_col.setSpacing(3)
            basis_col.addWidget(_lbl("Per Unit", f"{key}.unit"))
            unit_cb = self._build_unit_dropdown((v.get(key) or {}).get("unit") or current_unit)
            unit_cb.setMinimumHeight(32)
            unit_cb.wheelEvent = lambda event: event.ignore()
            unit_cb.currentIndexChanged.connect(lambda _=0, cb=unit_cb: self._on_eol_unit_changed(cb))
            self._eol_unit_cbs.append(unit_cb)
            self._eol_unit_last[unit_cb] = unit_cb.currentData()
            basis_col.addWidget(unit_cb)
            row.addLayout(basis_col, stretch=1)
            rate_col = QVBoxLayout()
            rate_col.setSpacing(3)
            rate_lbl = _lbl("", f"{key}.rate")
            self._eol_rate_lbls.append((rate_lbl, label))
            rate_col.addWidget(rate_lbl)
            rate_col.addWidget(rate_in)
            row.addLayout(rate_col, stretch=1)
            el.addLayout(row)

        # the entered end-of-life inputs (dumping's share is worked out)
        self._eol_inputs = (self.reuse_pct_in, self.reuse_rate_in, self.scrap_pct_in,
                            self.scrap_rate_in, self.dumping_rate_in)

        self.reuse_pct_in.textChanged.connect(self._update_eol_shares)
        self.scrap_pct_in.textChanged.connect(self._update_eol_shares)
        self.unit_in.currentIndexChanged.connect(self._update_eol_rate_header)
        self._update_eol_shares()
        self._update_eol_rate_header()

        root.addWidget(self.eol_container)

        # ── Conversion Factors ────────────────────────────────────────────
        # One row each for carbon and the End-of-life routes, shown only while
        # it is included: 1 material unit = ? of the kind of unit its Per Unit
        # is. A row is filled and disabled when the units convert by
        # themselves, or when a row above already asks for that kind (one
        # answer per kind). The section hides when no row is shown.
        self._cf_divider = _divider()
        root.addWidget(self._cf_divider)
        self._cf_title = QLabel("Conversion Factors")
        self._cf_title.setStyleSheet(f"font-weight: 600; font-size: {FS_MD}pt;")
        root.addWidget(self._cf_title)
        self._cf_heading = QLabel("")  # "1 m equals:"
        self._cf_heading.setProperty("tone", "secondary")
        root.addWidget(self._cf_heading)
        cf_grid = QGridLayout()
        cf_grid.setHorizontalSpacing(12)
        cf_grid.setVerticalSpacing(6)
        self._cf_inputs = {}     # {who: QLineEdit}
        self._cf_unit_lbls = {}  # {who: QLabel} the unit its answer is in
        self._cf_names = {}      # {who: QLabel} the row's name
        for r, who in enumerate(("Carbon", *(label for _, label in EOL_ROUTES))):
            name_lbl = QLabel(who)
            cf_grid.addWidget(name_lbl, r, 0)
            self._cf_names[who] = name_lbl
            inp = QLineEdit()
            inp.setMinimumHeight(32)
            inp.setMinimumWidth(220)  # room for a hint such as "weight of 1 m, e.g. 46.1"
            inp.setValidator(dbl)
            inp.textChanged.connect(lambda text, w=who: self._on_cf_answer(w, text))
            cf_grid.addWidget(inp, r, 1)
            unit_lbl = QLabel("")
            cf_grid.addWidget(unit_lbl, r, 2)
            self._cf_inputs[who] = inp
            self._cf_unit_lbls[who] = unit_lbl
        cf_grid.setColumnStretch(3, 1)
        root.addLayout(cf_grid)
        # after addLayout: setTabOrder needs both widgets in the same window
        prev = self.dumping_rate_in  # Tab goes on from the last rate into the rows
        for inp in self._cf_inputs.values():
            QWidget.setTabOrder(prev, inp)
            prev = inp
        self._cf_rows = {}         # {who: (kind, ask_unit)} of the rows that ask
        self._cf_owner = {}        # {kind: who} the row that takes the answer
        self._cf_db_lock = False   # carbon's row follows the DB lock
        self._cf_all_lock = False  # the Excel lock covers every row
        self._is_frozen = False
        # the answers are per 1 material unit: they're dropped when it changes
        _mat0 = self.unit_in.currentData()
        self._cf_mat = _mat0 if self._usable(_mat0) else None

        root.addStretch()

        # ── Button bar ────────────────────────────────────────────────────
        btn_bar = QWidget()
        btn_bar.setObjectName("btn_bar")
        btn_bar.setStyleSheet(
            f"#btn_bar {{ border-top: 1px solid {get_token('surface_mid')}; }}"
        )
        btn_layout = QHBoxLayout(btn_bar)
        btn_layout.setContentsMargins(20, 10, 20, 10)
        btn_layout.setSpacing(8)

        self.custom_db_btn = QPushButton("Save to Custom DB…")
        self.custom_db_btn.setMinimumHeight(34)
        self.custom_db_btn.setMinimumWidth(150)
        self.custom_db_btn.setToolTip(
            "Save this material to a user-created custom database"
        )
        self.custom_db_btn.clicked.connect(self._on_save_to_custom_db)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setMinimumHeight(34)
        self.cancel_btn.setMinimumWidth(90)
        self.cancel_btn.clicked.connect(self.reject)

        self.save_btn = QPushButton(
            "Update Changes" if self.is_edit else "Add to Table"
        )
        self.save_btn.setMinimumHeight(34)
        self.save_btn.setMinimumWidth(120)
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.validate_and_accept)

        btn_layout.addWidget(self.custom_db_btn)
        btn_layout.addStretch()
        btn_layout.addWidget(self.cancel_btn)
        btn_layout.addWidget(self.save_btn)
        outer.addWidget(btn_bar)

        # ── Disable save/db buttons when project is locked ────────────────
        # Walk up the parent chain to find the ProjectWindow._frozen flag.
        # Works regardless of which module opens this dialog.
        _w, _frozen = parent, False
        while _w is not None:
            if hasattr(_w, "_frozen"):
                _frozen = bool(_w._frozen)
                break
            _w = _w.parent() if callable(getattr(_w, "parent", None)) else None
        if _frozen:
            # Buttons
            self.custom_db_btn.setEnabled(False)
            self.save_btn.setEnabled(False)

            # Text inputs → read-only
            for _w in (
                self.name_in,
                self.qty_in,
                self.rate_in,
                self.src_in,
                self.carbon_em_in,
                *self._eol_inputs,
            ):
                _w.setReadOnly(True)
            self._is_frozen = True

            # Dropdowns and checkboxes → disabled
            for _w in (
                self.unit_in,
                self.carbon_denom_cb,
                self._allow_edit_chk,
                self.carbon_chk,
                self.eol_chk,
                *self._eol_unit_cbs,
            ):
                _w.setEnabled(False)

            # Optional widgets (may be None)
            if self.sor_cb:
                self.sor_cb.setEnabled(False)
            if self.type_filter_cb:
                self.type_filter_cb.setEnabled(False)

        # ── Freeze fields for emissions_only / end_of_life_only modes ───
        if emissions_only:
            for w in (
                self.name_in,
                self.qty_in,
                self.rate_in,
                self.src_in,
                *self._eol_inputs,
            ):
                w.setReadOnly(True)
            self.unit_in.setEnabled(False)
            self.eol_chk.setEnabled(False)
            for cb in self._eol_unit_cbs:
                cb.setEnabled(False)
            self.save_btn.setText("Save Emission Data")
        elif end_of_life_only:
            for w in (
                self.name_in,
                self.qty_in,
                self.rate_in,
                self.src_in,
                self.carbon_em_in,
                self.carbon_src_in,
            ):
                w.setReadOnly(True)
            self.unit_in.setEnabled(False)
            self.carbon_chk.setEnabled(False)
            self.carbon_denom_cb.setEnabled(False)
            self.save_btn.setText("Save End-of-life Data")

        # ── Wire signals ──────────────────────────────────────────────────
        self.carbon_chk.toggled.connect(self.carbon_container.setVisible)
        self.eol_chk.toggled.connect(self.eol_container.setVisible)
        self.carbon_container.setVisible(self.carbon_chk.isChecked())
        self.eol_container.setVisible(self.eol_chk.isChecked())

        self.carbon_denom_cb.currentIndexChanged.connect(
            self._on_denom_combobox_changed
        )
        self.carbon_em_in.textChanged.connect(self._update_formula_preview)
        self.qty_in.textChanged.connect(self._update_formula_preview)
        # the Conversion Factors rows follow what is included and in use
        self.carbon_chk.toggled.connect(self._update_cf)
        self.eol_chk.toggled.connect(self._update_cf)
        for w in self._eol_inputs:
            w.textChanged.connect(self._update_cf)

        self._update_cf()
        self._ui_ready = True

        # ── Re-apply DB lock when editing a previously SOR-filled material ──
        if self.is_edit and _origin in ("internal_db", "custom_db", "excel"):
            self._sor_item = self._db_original
            self._sor_filled_name = v.get("material_name", "")  # no re-autofill on open
            if _origin == "excel":
                self._allow_edit_chk.setText("Allow editing Excel-imported values")
            self._allow_edit_chk.setEnabled(True)
            # Restore checkbox + lock state directly from what was saved
            saved_allow_edit = s.get("allow_edit_checked", False)
            self._allow_edit_chk.blockSignals(True)
            self._allow_edit_chk.setChecked(saved_allow_edit)
            self._allow_edit_chk.blockSignals(False)
            self._lock_autofilled_fields(not saved_allow_edit)
            if saved_allow_edit and not self.end_of_life_only:
                self._sor_carbon_available = True
                self.carbon_chk.setEnabled(True)
            # emissions_only mode must be able to edit carbon fields regardless of lock state
            if self.emissions_only:
                self.carbon_em_in.setReadOnly(False)
                self.carbon_denom_cb.setEnabled(True)
                self.carbon_src_in.setReadOnly(False)

    # ── SOR / suggestion helpers ──────────────────────────────────────────

    def _reload_suggestions(self):
        if not self._sor_db_key or self._sor_db_key == self._NO_SUGGESTIONS_CODE:
            self._suggestions = {}
            self.name_in.setCompleter(None)
            self._active_completer = None
            return

        db_keys = [self._sor_db_key]

        comp_filter  = None
        sheet_filter = None
        if self.type_filter_cb is not None:
            filter_data = self.type_filter_cb.currentData()
            if isinstance(filter_data, dict):
                comp_filter  = filter_data.get("component")
                sheet_filter = filter_data.get("sheet")
            # None means "All components" — no filter
        else:
            comp_filter = self._comp_name

        self._suggestions = _load_material_suggestions(
            db_keys=db_keys, comp_name=comp_filter, sheet_name=sheet_filter
        )

        # Stamp a _searchable_name temp key on every item: "Name  |  ID" when an
        # ID exists, otherwise just "Name". This is the single display + lookup key
        # used by the completer — no separate mapping dict needed.
        for name, item in self._suggestions.items():
            raw_id = item.get("src_id")
            src_id = str(raw_id).strip() if raw_id not in (None, "", 0, 0.0) else ""
            item["_searchable_name"] = f"{name}  |  {src_id}" if src_id else name

        if self._suggestions:
            if self._active_completer is None:
                self._active_completer = QCompleter(self)
                self._active_completer.setCompletionMode(
                    QCompleter.UnfilteredPopupCompletion
                )
                self._active_completer.setCaseSensitivity(Qt.CaseInsensitive)
                self._active_completer.setMaxVisibleItems(10)

                # styled in main.qss with the combo box drop-down list
                self._active_completer.popup().setObjectName("suggestPopup")

                self._active_completer.activated.connect(self._on_suggestion_selected)
                self.name_in.setCompleter(self._active_completer)
            # Re-filter with current text whenever suggestions are reloaded
            self._on_name_search_changed(self.name_in.text())
        else:
            self.name_in.setCompleter(None)
            self._active_completer = None

    def _on_name_search_changed(self, text: str):
        """
        Filter completer suggestions using order-independent token matching.

        Each item carries a _searchable_name temp key: "Name  |  ID" when the
        item has an ID, otherwise just "Name". The completer displays and passes
        back this string; _on_suggestion_selected resolves it to the real name.

        Special token: "?" → show all suggestions.
        """
        if not self._suggestions:
            return
        q = text.strip()

        # ── Exact name match → autofill (add mode only) ───────────────────────
        _q_lower = q.lower()
        _exact_key = next(
            (k for k in self._suggestions if k.lower() == _q_lower), None
        ) if not self._skip_suggestions and q != self._sor_filled_name else None
        if _exact_key is not None:
            if self._ui_ready and not self.is_edit:
                self._on_suggestion_selected(self._suggestions[_exact_key]["_searchable_name"])
            return

        # Name no longer matches the autofilled suggestion → clear stale DB values.
        if self._ui_ready and self._sor_item is not None and q != self._sor_filled_name:
            if not (self.is_edit or self._db_original.get("action") == "excel"):
                self._reset_sor_state()
        if self._active_completer is None:
            return

        # ── Normal search: match _searchable_name (covers both name and ID) ───
        if not q or q == "?":
            filtered = sorted(item["_searchable_name"] for item in self._suggestions.values())
        else:
            filtered = sorted(
                item["_searchable_name"]
                for name, item in self._suggestions.items()
                if AdvancedSearchEngine.is_match(q, item["_searchable_name"])
            )
        self._active_completer.setModel(QStringListModel(filtered))
        if filtered and (q == "?" or q):
            self._active_completer.complete()

    def _reset_sor_state(self):
        """Clear DB-autofilled values when the user edits the name away from a suggestion."""
        self._sor_filling = True
        try:
            self.id_in.clear()
            self.rate_in.clear()
            self.src_in.clear()
            self.carbon_em_in.clear()
            self._set_carbon_cf(None)  # only carbon's came from the DB
            self.carbon_chk.setEnabled(True)
        finally:
            self._sor_filling = False
        self._sor_item = None
        self._sor_filled_name = None
        self._lock_autofilled_fields(False)  # before _db_original is cleared: it decides the Excel lock
        self._db_original = {}
        self._user_edited_snapshot = {}
        self._allow_edit_chk.blockSignals(True)
        self._allow_edit_chk.setChecked(False)
        self._allow_edit_chk.blockSignals(False)
        self._allow_edit_chk.setEnabled(False)
        self._sor_carbon_available = True
        self.carbon_chk.setEnabled(True)
        self._update_cf()

    def _populate_type_filter(self, search_cat: dict = None, preselect_str: str = None):
        """
        Populate the type filter combo.

        search_cat  — {"component": ..., "sheet": ...} from the component registry.
                      Exact match on both fields first; falls back to component-only
                      match; falls back to index 0 (All components) if nothing found.
        preselect_str — plain component name string used when switching databases.
        """
        db_keys = None
        if self._sor_db_key and self._sor_db_key != self._NO_SUGGESTIONS_CODE:
            db_keys = [self._sor_db_key]

        pairs = _list_sor_sheet_components(db_keys=db_keys)

        self.type_filter_cb.blockSignals(True)
        self.type_filter_cb.clear()
        self.type_filter_cb.addItem("All components", None)
        for comp, sheet in pairs:
            self.type_filter_cb.addItem(f"{comp}  |  {sheet}", {"component": comp, "sheet": sheet})

        # Determine what to look for
        want_comp  = None
        want_sheet = None
        if search_cat and isinstance(search_cat, dict):
            want_comp  = (search_cat.get("component") or "").strip().lower()
            want_sheet = (search_cat.get("sheet")     or "").strip().lower()
        elif preselect_str:
            want_comp = preselect_str.strip().lower()

        best_idx        = 0
        comp_only_match = 0

        if want_comp:
            for i in range(1, self.type_filter_cb.count()):
                d = self.type_filter_cb.itemData(i) or {}
                c = d.get("component", "").lower()
                s = d.get("sheet",     "").lower()
                if c == want_comp:
                    if want_sheet and s == want_sheet:
                        best_idx = i
                        break           # exact match — nothing better
                    elif not comp_only_match:
                        comp_only_match = i  # remember first comp-only hit
            if best_idx == 0:
                best_idx = comp_only_match  # use comp-only if no exact; 0 = All components

        self.type_filter_cb.setCurrentIndex(best_idx)
        self.type_filter_cb.blockSignals(False)

    def _on_sor_changed(self):
        if self.sor_cb and self.sor_cb.currentData() == self._NO_SUGGESTIONS_CODE:
            if self.type_filter_cb is not None:
                self.type_filter_cb.setEnabled(False)
            self._on_skip_suggestion()
            return
        if self.type_filter_cb is not None:
            self.type_filter_cb.setEnabled(True)
            current_data = self.type_filter_cb.currentData()
            if isinstance(current_data, dict):
                preselect_str = current_data.get("component") or self._comp_name
            else:
                preselect_str = self._comp_name
            self._populate_type_filter(preselect_str=preselect_str)
        self._restore_suggestions()

    def _on_type_filter_changed(self):
        if not self.is_edit:
            self._clear_fields()
        self._restore_suggestions()

    def _restore_suggestions(self):
        """Re-enable the suggestion system (called when the user switches database/type filter)."""
        self._skip_suggestions = False
        self._reload_suggestions()
        if self._skip_btn is not None:
            self._skip_btn.setVisible(True)

    def _on_skip_suggestion(self):
        """User chose to enter all fields manually - bypass the suggestion system."""
        self._skip_suggestions = True
        self._reset_sor_state()
        self.name_in.setCompleter(None)
        self._active_completer = None
        if self._skip_btn is not None:
            self._skip_btn.setVisible(False)

    def _excel_lock_covers_all(self) -> bool:
        """An Excel row's name, quantity and end-of-life also came from the
        file, so in the full dialog the Excel lock covers every input.
        (The emissions-only / end-of-life-only dialogs keep their own read-only set.)"""
        return self._db_original.get("action") == "excel" and not (
            self.emissions_only or self.end_of_life_only
        )

    def _lock_autofilled_fields(self, lock: bool):
        # qty_in is always freely editable; everything else is DB-filled.
        self.unit_in.setEnabled(not lock)
        self.id_in.setReadOnly(lock)
        self.rate_in.setReadOnly(lock)
        self.src_in.setReadOnly(lock)
        # the End-of-life dialog never edits carbon (and doesn't check it on save)
        carbon_lock = lock or self.end_of_life_only
        self.carbon_em_in.setReadOnly(carbon_lock)
        self.carbon_denom_cb.setEnabled(not carbon_lock)
        self.carbon_src_in.setReadOnly(carbon_lock)
        # the DB lock covers carbon's conversion factor row only
        self._cf_db_lock = lock
        self._cf_all_lock = lock and self._excel_lock_covers_all()
        self._update_cf()
        if self._excel_lock_covers_all():
            self.name_in.setReadOnly(lock)
            self.qty_in.setReadOnly(lock)
            for w in self._eol_inputs:
                w.setReadOnly(lock)
            for cb in self._eol_unit_cbs:
                cb.setEnabled(not lock)
            self.carbon_chk.setEnabled(not lock)
            self.eol_chk.setEnabled(not lock)

    def _on_allow_edit_toggled(self, checked: bool):
        """Unlock autofilled fields when checked; restore values and re-lock when unchecked."""
        if checked:
            if self._user_edited_snapshot:
                # Restore previously saved user edits instead of blanking the fields
                self._sor_filling = True
                try:
                    snap = self._user_edited_snapshot
                    self.id_in.setText(snap.get("src_id", ""))
                    self.rate_in.setText(snap.get("rate", ""))
                    if snap.get("unit_idx", -1) >= 0:
                        self.unit_in.setCurrentIndex(snap["unit_idx"])
                    self.src_in.setText(snap.get("src", ""))
                    self.carbon_em_in.setText(snap.get("carbon_em", ""))
                    if snap.get("carbon_denom_idx", -1) >= 0:
                        self.carbon_denom_cb.setCurrentIndex(snap["carbon_denom_idx"])
                    self.carbon_src_in.setText(snap.get("carbon_src", ""))
                    self._cf_answers = dict(snap.get("cf_answers", {}))
                    self.carbon_chk.setChecked(snap.get("carbon_chk", False))
                    if "eol_texts" in snap:
                        self.eol_chk.setChecked(snap["eol_chk"])
                        for w, text in zip(self._eol_inputs, snap["eol_texts"]):
                            w.setText(text)
                finally:
                    self._sor_filling = False
            else:
                # First time allowing edit - only clear source attribution fields.
                # Intended, not a bug: once the user edits DB/Excel-filled values,
                # the original source no longer backs them, so they must give
                # their own rate source and carbon source.
                self._sor_filling = True
                self.src_in.clear()
                self.carbon_src_in.clear()
                self._sor_filling = False
            self._sor_carbon_available = True
            self.carbon_chk.setEnabled(True)
            self._update_cf()  # show the restored conversion factors
        else:
            _restore_source = self._sor_item or (self._db_original if self._db_original else None)
            if _restore_source is not None:
                # Snapshot all current user-edited values before overwriting with DB values
                self._user_edited_snapshot = {
                    "src_id": self.id_in.text(),
                    "rate": self.rate_in.text(),
                    "unit_idx": self.unit_in.currentIndex(),
                    "src": self.src_in.text(),
                    "carbon_em": self.carbon_em_in.text(),
                    "carbon_denom_idx": self.carbon_denom_cb.currentIndex(),
                    "carbon_src": self.carbon_src_in.text(),
                    "cf_answers": dict(self._cf_answers),
                    "carbon_chk": self.carbon_chk.isChecked(),
                }
                if self._excel_lock_covers_all():
                    # end-of-life is overwritten from the file below; anywhere
                    # else it's never touched, so it's not kept or put back
                    self._user_edited_snapshot["eol_chk"] = self.eol_chk.isChecked()
                    self._user_edited_snapshot["eol_texts"] = [w.text() for w in self._eol_inputs]
                # Restore all values from the DB suggestion that was selected
                self._sor_filling = True
                try:
                    item = _restore_source
                    self.id_in.setText(str(item.get("src_id", "") or ""))

                    unit = item.get("unit", "")
                    if unit:
                        idx = _resolve_unit_code(unit, self.unit_in)
                        if idx >= 0:
                            self.unit_in.setCurrentIndex(idx)

                    self.rate_in.setText(_field_text(item.get("rate")))

                    src = item.get("rate_src", "")
                    self.src_in.setText(
                        str(src) if src not in ("", None) else ""
                    )

                    carbon_src = item.get("carbon_emission_src", "")
                    self.carbon_src_in.setText(
                        str(carbon_src)
                        if carbon_src not in ("", None)
                        else ""
                    )

                    carbon = item.get("carbon_emission")
                    denom = item.get("carbon_emission_units_den")
                    carbon_available = carbon not in ("", None) and denom not in ("", None)
                    self._sor_carbon_available = carbon_available
                    if carbon_available:
                        self.carbon_em_in.setText(_field_text(carbon))
                        didx = _resolve_unit_code(denom, self.carbon_denom_cb)
                        if didx >= 0:
                            self.carbon_denom_cb.setCurrentIndex(didx)
                    else:
                        self.carbon_em_in.setText("")
                        self.carbon_denom_cb.setCurrentIndex(
                            self.carbon_denom_cb.findData(_PLACEHOLDER)
                        )
                    self._sor_carbon_available = carbon_available
                    self.carbon_chk.setChecked(carbon_available)
                    self.carbon_chk.setEnabled(carbon_available)

                    self._set_carbon_cf(item.get("conversion_factor"))

                    if item.get("action") == "excel":
                        # name and quantity came from the file too: put them back
                        self.name_in.setText(item.get("name") or "")
                        self.qty_in.setText(item.get("quantity") or "")
                    if self._excel_lock_covers_all():
                        # so did end-of-life, but the single-section dialogs leave it alone
                        eol = [item.get(k) or "" for k in _EXCEL_EOL_KEYS]
                        for w, text in zip(self._eol_inputs, eol):
                            w.setText(text)
                        self.eol_chk.setChecked(any(eol))
                finally:
                    self._sor_filling = False
                self._update_cf()
            else:
                # No DB suggestion - restore the sources saved at check time, or the originals
                restore_src = getattr(self, "_pre_allow_edit_source", None)
                if restore_src is None:
                    restore_src = self._original_source
                restore_carbon_src = getattr(self, "_pre_allow_edit_carbon_src", None)
                if restore_carbon_src is None:
                    restore_carbon_src = self._original_carbon_src
                self._sor_filling = True
                if restore_src:
                    self.src_in.setText(restore_src)
                if restore_carbon_src:
                    self.carbon_src_in.setText(restore_carbon_src)
                self._sor_filling = False

        self._lock_autofilled_fields(not checked)
        if self.end_of_life_only:
            self.carbon_chk.setEnabled(False)  # enabled above; this dialog never edits carbon

    def _on_save_to_custom_db(self):
        if not self.name_in.text().strip():
            QMessageBox.warning(
                self,
                "Missing Name",
                "A material name is required before saving.",
            )
            return

        try:
            if CustomMaterialDB is None:
                raise ImportError("custom_material_db not available")
            cdb = CustomMaterialDB()
            existing = cdb.list_db_names()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Could not open custom database:\n{e}")
            return

        dlg = _SaveToCustomDBDialog(existing, parent=self)
        if not dlg.exec():
            return

        db_name = dlg.selected_name()
        try:
            cdb.save_material(db_name, self.get_values())
            QMessageBox.information(
                self,
                "Saved",
                f"Material saved to '{db_name}'.\n"
                f"It will appear in suggestions next time you open this dialog.",
            )
        except Exception as e:
            QMessageBox.critical(self, "Save Failed", str(e))

    # ── Suggestion auto-fill ──────────────────────────────────────────────

    def _on_suggestion_selected(self, display: str):
        # display is item["_searchable_name"] — resolve back to the real name key.
        name, item = next(
            ((n, it) for n, it in self._suggestions.items()
             if it.get("_searchable_name") == display),
            (None, None),
        )
        if item is None:
            return

        # New suggestion - discard any snapshot from a previous suggestion's edit session
        self.id_in.setText(str(item.get("src_id", "") or ""))
        self._user_edited_snapshot = {}
        self._sor_filling = True
        try:
            # Write the plain name into the field while _sor_filling suppresses
            # field-change signals — prevents _reset_sor_state firing mid-autofill.
            self._sor_filled_name = name
            self.name_in.setText(name)
            unit = item.get("unit", "")
            unit_filled = bool(unit)
            if unit_filled:
                idx = _resolve_unit_code(unit, self.unit_in)
                if idx >= 0:
                    self.unit_in.setCurrentIndex(idx)

            rate = item.get("rate", "")
            rate_filled = rate not in ("", None)
            if rate_filled:
                self.rate_in.setText(fmt(rate))

            src = item.get("rate_src", "")
            src_filled = src not in ("", None)
            if src_filled:
                self.src_in.setText(str(src))

            carbon = item.get("carbon_emission")
            denom = item.get("carbon_emission_units_den")
            carbon_available = carbon not in ("", None) and denom not in ("", None)
            self._sor_carbon_available = carbon_available

            if carbon_available:
                self.carbon_em_in.setText(fmt(carbon))
                didx = _resolve_unit_code(denom, self.carbon_denom_cb)
                if didx >= 0:
                    self.carbon_denom_cb.setCurrentIndex(didx)
            else:
                self.carbon_em_in.setText("")
                self.carbon_denom_cb.setCurrentIndex(
                    self.carbon_denom_cb.findData(_PLACEHOLDER)
                )
            self.carbon_chk.setChecked(carbon_available)
            self.carbon_chk.setEnabled(carbon_available)

            carbon_src = item.get("carbon_emission_src", "")
            self.carbon_src_in.setText(
                str(carbon_src) if carbon_src not in ("", None) else ""
            )

            self._set_carbon_cf(item.get("conversion_factor"))

            self._sor_item = item
            self._sor_filled_name = name

            # Snapshot original DB values (written once; never overwritten on re-open).
            # Store the full item so every field is available for modification detection.
            if not self._db_original:
                _db_key = item.get("db_key", "") or self._sor_db_key
                _action = (
                    "custom_db" if _db_key.startswith("custom::") else "internal_db"
                )
                self._db_original = {
                    **item,
                    "action": _action,
                    "db_key": _db_key,
                }

        finally:
            self._sor_filling = False

        self._update_cf()

        self._allow_edit_chk.blockSignals(True)
        self._allow_edit_chk.setChecked(False)
        self._allow_edit_chk.blockSignals(False)
        self._allow_edit_chk.setEnabled(True)
        self._lock_autofilled_fields(True)

    # ── Unit model helpers ────────────────────────────────────────────────

    def _build_full_unit_model(self) -> QStandardItemModel:
        model = QStandardItemModel()

        placeholder = QStandardItem("─ Select unit ─")
        placeholder.setData(_PLACEHOLDER, Qt.UserRole)
        model.appendRow(placeholder)

        for dim, units in _CONSTRUCTION_UNITS.units.items():
            sep = QStandardItem(f"── {dim} ──")
            sep.setFlags(Qt.ItemFlag(0))
            model.appendRow(sep)
            for code, info in units.items():
                si_val = UNIT_TO_SI.get(code)
                si_unit_code = SI_BASE_UNITS.get(dim, "")
                sym = (
                    _unit_sym(code)
                    if code in UNIT_DISPLAY
                    else info["name"].split(",")[0].strip()
                )
                si_sym = _unit_sym(si_unit_code)
                short_name = info["name"].split(",")[-1].strip()
                item = QStandardItem(f"{sym} ({short_name})")
                item.setData(code, Qt.UserRole)
                tooltip = (
                    f"1 {sym} = {si_val:g} {si_sym}  |  Example: {info['example']}"
                    if si_val is not None and si_val != 1.0
                    else f"SI base unit  |  Example: {info['example']}"
                )
                item.setData(tooltip, Qt.ToolTipRole)
                model.appendRow(item)

        _global_custom = get_custom_units()
        if _global_custom:
            sep_c = QStandardItem("── Custom ──")
            sep_c.setFlags(Qt.ItemFlag(0))
            model.appendRow(sep_c)
            for cu in _global_custom:
                display = (
                    f"{cu['symbol']} - {cu['name']}" if cu.get("name") else cu["symbol"]
                )
                item = QStandardItem(display)
                item.setData(cu["symbol"], Qt.UserRole)
                item.setData(
                    f"Custom: 1 {cu['symbol']} = {cu['to_si']:g} {cu.get('si_unit', '')}  |  {cu.get('dimension', '')}",
                    Qt.ToolTipRole,
                )
                model.appendRow(item)

        sep2 = QStandardItem("──────────────")
        sep2.setFlags(Qt.ItemFlag(0))
        model.appendRow(sep2)
        add_item = QStandardItem("+ Add Custom Unit...")
        add_item.setData(self._CUSTOM_CODE, Qt.UserRole)
        model.appendRow(add_item)

        return model

    def _build_unit_dropdown(self, current_unit: str, _=None) -> QComboBox:
        cb = QComboBox()
        cb.setMinimumHeight(30)
        cb.setModel(self._build_full_unit_model())
        # aliases (cum, rmt, MT...) and unknown units resolve like DB units do
        idx = _resolve_unit_code(current_unit, cb)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        return cb

    def _get_unit_info(self, code: str):
        return _get_unit_info_impl(code)

    _DB_NA = frozenset({"", None})

    def _compute_modified_fields(self) -> list:
        """
        Compare current dialog values against the immutable DB snapshot.
        Returns a list of field names whose values differ from the DB original.
        Empty list means either no DB source or no changes made.
        """
        orig = self._db_original
        if not orig:
            return []

        modified = []

        # Unit
        orig_unit = orig.get("unit", "")
        if orig_unit and self.unit_in.currentData() != orig_unit:
            modified.append("unit")

        # Rate
        orig_rate = orig.get("rate", "")
        if orig_rate not in self._DB_NA:
            try:
                if abs(float(self.rate_in.text() or 0) - float(orig_rate)) > 1e-9:
                    modified.append("rate")
            except (ValueError, TypeError):
                pass

        # Carbon emission factor
        orig_em = orig.get("carbon_emission", "")
        if orig_em not in self._DB_NA:
            try:
                if abs(float(self.carbon_em_in.text() or 0) - float(orig_em)) > 1e-9:
                    modified.append("carbon_emission")
            except (ValueError, TypeError):
                pass

        # Carbon denominator unit
        orig_denom = orig.get("carbon_emission_units_den", "")
        if orig_denom not in self._DB_NA:
            if self.carbon_denom_cb.currentData() != orig_denom:
                modified.append("carbon_emission_units_den")

        # Conversion factor
        orig_cf = orig.get("conversion_factor", "")
        if orig_cf not in self._DB_NA and orig_cf not in (0, 0.0):
            try:
                if abs((self._carbon_cf() or 0) - float(orig_cf)) > 1e-9:
                    modified.append("conversion_factor")
            except (ValueError, TypeError):
                pass

        return modified

    def _rebuild_unit_models(self, mat_sel: str = None, denom_sel: str = None, eol_sel: dict = None):
        # rate basis dropdowns keep their unit unless eol_sel names a new one
        eol_keep = {cb: cb.currentData() for cb in self._eol_unit_cbs}
        eol_keep.update(eol_sel or {})
        for cb, code in eol_keep.items():
            cb.blockSignals(True)
            cb.setModel(self._build_full_unit_model())
            idx = cb.findData(code) if code else -1
            if idx >= 0:
                cb.setCurrentIndex(idx)
            cb.blockSignals(False)

        self.unit_in.blockSignals(True)
        self.carbon_denom_cb.blockSignals(True)

        self.unit_in.setModel(self._build_full_unit_model())
        self.carbon_denom_cb.setModel(self._build_full_unit_model())

        if mat_sel:
            idx = self.unit_in.findData(mat_sel)
            if idx >= 0:
                self.unit_in.setCurrentIndex(idx)
        if denom_sel:
            idx = self.carbon_denom_cb.findData(denom_sel)
            if idx >= 0:
                self.carbon_denom_cb.setCurrentIndex(idx)

        self.unit_in.blockSignals(False)
        self.carbon_denom_cb.blockSignals(False)

    def _add_custom_unit(self, triggering_cb: QComboBox):
        prev_mat = self.unit_in.currentData()
        prev_denom = self.carbon_denom_cb.currentData()

        existing_syms = list(UNIT_TO_SI.keys()) + [
            c["symbol"] for c in get_custom_units()
        ]
        dialog = CustomUnitDialog(self, existing_symbols=existing_syms)
        if dialog.exec():
            cu = dialog.get_unit()
            # Persist to DB and refresh the global cache so all open dialogs see it
            try:
                if CustomMaterialDB is not None:
                    CustomMaterialDB().save_custom_unit(cu)
                load_custom_units()
            except Exception as exc:
                print(f"[MaterialDialog] Could not save custom unit: {exc}")
            new_sym = cu["symbol"]
            mat_sel = (
                new_sym
                if triggering_cb is self.unit_in
                else (prev_mat if prev_mat != self._CUSTOM_CODE else new_sym)
            )
            denom_sel = (
                new_sym
                if triggering_cb in (self.carbon_denom_cb, self.unit_in)
                else (prev_denom if prev_denom != self._CUSTOM_CODE else new_sym)
            )
            if triggering_cb is self.unit_in:
                # a new material unit is followed by carbon and every rate basis,
                # as any other material unit change is
                eol_sel = {cb: new_sym for cb in self._eol_unit_cbs}
            elif triggering_cb in self._eol_unit_cbs:
                eol_sel = {triggering_cb: new_sym}
            else:
                eol_sel = None
            self._rebuild_unit_models(mat_sel=mat_sel, denom_sel=denom_sel, eol_sel=eol_sel)
        else:
            if triggering_cb in self._eol_unit_cbs:
                prev = self._eol_unit_last.get(triggering_cb) or prev_mat  # cancelled: back to its unit
            else:
                prev = prev_mat if triggering_cb is self.unit_in else prev_denom
            restore = prev if (prev and prev != self._CUSTOM_CODE) else None
            triggering_cb.blockSignals(True)
            if restore:
                idx = triggering_cb.findData(restore)
                if idx >= 0:
                    triggering_cb.setCurrentIndex(idx)
            triggering_cb.blockSignals(False)

        self._update_cf()
        self._update_eol_rate_header()

    # ── Slots ─────────────────────────────────────────────────────────────

    def _on_unit_combobox_changed(self):
        code = self.unit_in.currentData()
        if code in (_PLACEHOLDER, None):
            return
        if code == self._CUSTOM_CODE:
            self._add_custom_unit(self.unit_in)
            return
        if code:
            self.carbon_denom_cb.blockSignals(True)
            didx = self.carbon_denom_cb.findData(code)
            if didx >= 0:
                self.carbon_denom_cb.setCurrentIndex(didx)
            self.carbon_denom_cb.blockSignals(False)
            # rate basis follows the material unit, as the carbon unit does
            for cb in getattr(self, "_eol_unit_cbs", ()):
                cb.blockSignals(True)
                idx = cb.findData(code)
                if idx >= 0:
                    cb.setCurrentIndex(idx)
                cb.blockSignals(False)
        self._update_cf()

    def _on_denom_combobox_changed(self):
        code = self.carbon_denom_cb.currentData()
        if code in (_PLACEHOLDER, None):
            return
        if code == self._CUSTOM_CODE:
            self._add_custom_unit(self.carbon_denom_cb)
            return
        self._update_cf()

    # ── End-of-life ───────────────────────────────────────────────────────

    def _update_eol_shares(self):
        """Dumping's share = 100 - reuse - scrap; each of reuse and scrap is
        capped at 100 - the other, so they never add up to over 100."""
        shares = eol_shares(self.reuse_pct_in.text(), self.scrap_pct_in.text())
        self.reuse_pct_in.validator().setTop(max(0.0, round(100.0 - shares["scrap"], DECIMAL_PLACES_CUSTOM)))
        self.scrap_pct_in.validator().setTop(max(0.0, round(100.0 - shares["reuse"], DECIMAL_PLACES_CUSTOM)))
        over = shares["dumping"] < 0  # only from saved values; typing can't pass 100
        self.dumping_pct_in.setText("" if over else f"{shares['dumping']:g}")
        self.dumping_pct_in.setPlaceholderText("Reuse + scrap over 100%" if over else "")

    def _on_eol_unit_changed(self, cb: QComboBox):
        if cb.currentData() == self._CUSTOM_CODE:
            self._add_custom_unit(cb)
            return
        self._update_eol_rate_header()
        self._update_cf()

    def _update_eol_rate_header(self):
        """Rate labels in the project currency per each route's rate basis."""
        for (lbl, label), cb in zip(self._eol_rate_lbls, self._eol_unit_cbs):
            code = cb.currentData()
            if self._usable(code):
                self._eol_unit_last[cb] = code
            unit = _unit_sym(code) if code not in (_PLACEHOLDER, None, "", self._CUSTOM_CODE) else "unit"
            lbl.setText(f"{label} Rate ({get_currency()}/{unit})")

    # ── Auto conversion factor ────────────────────────────────────────────

    def _usable(self, code) -> bool:
        return code not in (_PLACEHOLDER, None, "", self._CUSTOM_CODE)

    def _cf_needs(self) -> list:
        """(who, unit) for each thing in use that is converted from the
        material unit: carbon's Per Unit when included, and the rate basis of
        every End-of-life route with a share and a rate above 0."""
        needs = []
        if self.carbon_chk.isChecked() and self._usable(self.carbon_denom_cb.currentData()):
            needs.append(("Carbon", self.carbon_denom_cb.currentData()))
        if self.eol_chk.isChecked():
            shares = eol_shares(self.reuse_pct_in.text(), self.scrap_pct_in.text())
            rates = (self.reuse_rate_in, self.scrap_rate_in, self.dumping_rate_in)
            for (key, label), rate_in, cb in zip(EOL_ROUTES, rates, self._eol_unit_cbs):
                if shares[key] > 0 and (_num(rate_in.text()) or 0) > 0 and self._usable(cb.currentData()):
                    needs.append((label, cb.currentData()))
        return needs

    def _cf_unit_of(self, who: str):
        if who == "Carbon":
            return self.carbon_denom_cb.currentData()
        labels = [label for _, label in EOL_ROUTES]
        return self._eol_unit_cbs[labels.index(who)].currentData()

    def _update_cf(self):
        """Fill the Conversion Factors rows: each row's unit, value and
        whether it can be typed in. Only the first row in use of each kind
        takes the answer; the rows below of that kind show it."""
        if not hasattr(self, "_cf_unit_lbls"):
            return  # still building the dialog
        mat = self.unit_in.currentData()
        if self._usable(mat) and mat != self._cf_mat:
            # "1 m³ = 2400 kg" means nothing for another material unit
            if self._cf_mat is not None:
                self._cf_answers.clear()
            self._cf_mat = mat
        mat_ok = self._usable(mat)
        self._cf_heading.setText(f"1 {_unit_sym(mat)} equals:" if mat_ok
                                 else "Pick the material unit first.")
        mat_dim = self._get_unit_info(mat)[1] if mat_ok else None
        in_use = dict(self._cf_needs())
        self._cf_rows, self._cf_owner = {}, {}
        any_shown = False
        for who, inp in self._cf_inputs.items():
            shown_row = self._cf_included(who)
            any_shown = any_shown or shown_row
            for w in (self._cf_names[who], inp, self._cf_unit_lbls[who]):
                w.setVisible(shown_row)
            unit = self._cf_unit_of(who)
            text, shown, hint = "", "", ""
            if not (mat_ok and self._usable(unit)):
                reason = "Pick its Per Unit first."
            elif suggest_cf(mat, unit) is not None:
                text, shown = _cf_text(suggest_cf(mat, unit)), unit
                reason = "Converted automatically."
            else:
                kind, ask = next(iter(kinds_to_ask(mat, [unit]).items()))
                self._cf_rows[who] = (kind, ask)
                text, shown = self._cf_answers.get(kind, ""), ask
                h = _CF_HINTS.get((mat_dim, self._get_unit_info(ask)[1]))
                hint = f"{h[0].format(mat=_unit_sym(mat))}, {h[1]}" if h else ""
                if who not in in_use:
                    reason = ("Carbon is not included." if who == "Carbon"
                              else f"{who} is not in use - it needs a share and a rate.")
                elif kind in self._cf_owner:
                    reason = f"Same as {self._cf_owner[kind]}."
                else:
                    self._cf_owner[kind] = who
                    reason = self._cf_lock_reason(who)
            inp.blockSignals(True)
            if inp.text() != text:
                inp.setText(text)
            inp.blockSignals(False)
            inp.setPlaceholderText("" if reason else hint)
            inp.setEnabled(not reason)
            inp.setToolTip(reason)
            self._cf_unit_lbls[who].setText(_unit_sym(shown) if shown else "")
        for w in (self._cf_divider, self._cf_title, self._cf_heading):
            w.setVisible(any_shown)
        self._update_formula_preview()

    def _cf_included(self, who: str) -> bool:
        """A row is shown while it is included: carbon when ticked, a route
        when End-of-life is ticked and it has a share and a rate above 0."""
        if who == "Carbon":
            return self.carbon_chk.isChecked()
        if not self.eol_chk.isChecked():
            return False
        key = next(k for k, label in EOL_ROUTES if label == who)
        rate_in = {"reuse": self.reuse_rate_in, "scrap": self.scrap_rate_in,
                   "dumping": self.dumping_rate_in}[key]
        share = eol_shares(self.reuse_pct_in.text(), self.scrap_pct_in.text())[key]
        return share > 0 and (_num(rate_in.text()) or 0) > 0

    def _cf_lock_reason(self, who: str) -> str:
        """Why a row that takes an answer can't be typed in (its tooltip),
        or "": a frozen project; the Excel lock (every row); a row the dialog
        doesn't save; the DB lock (carbon's row)."""
        if self._is_frozen:
            return "The project is locked."
        unlock = f'tick "{self._allow_edit_chk.text()}" to change it.'
        if self._cf_all_lock:
            return f"Filled from the Excel file - {unlock}"
        if who == "Carbon" and self.end_of_life_only:
            return "Carbon's factor is edited with its emissions."
        if who != "Carbon" and self.emissions_only:
            return "Edited with End-of-life."
        # the emissions-only dialog edits carbon whatever the DB lock
        if who == "Carbon" and self._cf_db_lock and not self.emissions_only:
            return f"Carbon's factor comes from the database - {unlock}"
        return ""

    def _on_cf_answer(self, who: str, text: str):
        row = self._cf_rows.get(who)
        if row is None or self._cf_owner.get(row[0]) != who:
            return
        self._cf_answers[row[0]] = text
        self._update_cf()  # the rows below of this kind show it too

    def _cf_row_for(self, who: str):
        """(kind, ask_unit) of the row *who* uses, or None."""
        return self._cf_rows.get(who)

    def _focus_cf_row(self, who: str):
        """Go to the row that takes *who*'s answer."""
        row = self._cf_row_for(who)
        inp = self._cf_inputs.get(self._cf_owner.get(row[0])) if row else None
        if inp is not None and inp.isEnabled():
            self._scroll.ensureWidgetVisible(inp)
            inp.setFocus()

    def _route_cf_problems(self) -> list:
        """A warning for each End-of-life route in use whose conversion factor
        is blank: its rate can't be applied, so it adds nothing."""
        if not self.eol_chk.isChecked() or self.emissions_only:
            return []
        mat = self.unit_in.currentData()
        if not self._usable(mat):
            return []
        problems = []
        for who, unit in self._cf_needs():
            if who == "Carbon" or cf_for_unit(mat, unit, self._cf_values()) is not None:
                continue
            _, ask_unit = self._cf_row_for(who) or (None, unit)
            problems.append((
                "warning", "Conversion Factors",
                f"{who} rate is per {_unit_sym(unit)} but 1 {_unit_sym(mat)} = ? "
                f"{_unit_sym(ask_unit)} under Conversion Factors is blank - "
                f"{who.lower()} adds nothing.", None, who))
        return problems

    def _cf_values(self) -> dict:
        """The answered rows as numbers: {kind: value}, blanks and 0 left out."""
        return {k: _num(t) for k, t in self._cf_answers.items() if (_num(t) or 0) > 0}

    def _carbon_cf(self):
        """Carbon's cf: how many of its Per Unit are in 1 material unit.
        Worked out when the units convert by themselves; else from the
        Conversion Factors answers. None when it can't be told yet."""
        mat = self.unit_in.currentData()
        den = self.carbon_denom_cb.currentData()
        if not (self._usable(mat) and self._usable(den)):
            return None
        return cf_for_unit(mat, den, self._cf_values())

    def _set_carbon_cf(self, cf):
        """Put a carbon cf (from a DB or Excel item) into its Conversion
        Factors answer, for the units now selected."""
        self._update_cf()  # first drop answers of an old material unit
        mat = self.unit_in.currentData()
        den = self.carbon_denom_cb.currentData()
        if self._usable(mat) and self._usable(den):
            ans = answer_for_cf(mat, den, cf)
            if ans:
                kind, value = ans
                if value is None:
                    self._cf_answers.pop(kind, None)
                else:
                    self._cf_answers[kind] = _cf_text(value)
        self._update_cf()

    # ── Formula preview ───────────────────────────────────────────────────

    def _update_formula_preview(self):
        try:
            qty = float(self.qty_in.text() or 0)
            ef = float(self.carbon_em_in.text() or 0)
            cf = self._carbon_cf() or 0

            mat_code = self.unit_in.currentData() or ""
            mat_sym = _unit_sym(mat_code)
            denom_code = self.carbon_denom_cb.currentData() or ""
            denom_sym = _unit_sym(denom_code)

            if qty > 0 and ef > 0 and cf > 0:
                total = qty * cf * ef
                if cf == 1.0:
                    self.formula_lbl.setText(
                        f"{qty:g} {mat_sym}  ×  {ef:g} kgCO₂e/{denom_sym}"
                        f"  =  {fmt_comma(total)} kgCO₂e"
                    )
                else:
                    self.formula_lbl.setText(
                        f"{qty:g} {mat_sym}  ×  {cf:g} {denom_sym}/{mat_sym}  ×  {ef:g} kgCO₂e/{denom_sym}"
                        f"  =  {fmt_comma(total)} kgCO₂e"
                    )
                self.formula_lbl.setVisible(True)
            else:
                self.formula_lbl.setVisible(False)
        except (ValueError, ZeroDivisionError):
            self.formula_lbl.setVisible(False)

    # ── Validation ────────────────────────────────────────────────────────

    def validate_and_accept(self):
        unit = self.unit_in.currentData()
        den = self.carbon_denom_cb.currentData()
        problems = check_material(
            name=self.name_in.text(),
            unit="" if unit == _PLACEHOLDER else unit,
            quantity=self.qty_in.text(),
            rate=self.rate_in.text(),
            # the emissions-only / end-of-life-only dialogs check only what they edit
            carbon_on=self.carbon_chk.isChecked() and not self.end_of_life_only,
            carbon_den="" if den == _PLACEHOLDER else den,
            emission=self.carbon_em_in.text(),
            conversion=self._carbon_cf(),
            eol_on=self.eol_chk.isChecked() and not self.emissions_only,
            reuse_pct=self.reuse_pct_in.text(),
            reuse_rate=self.reuse_rate_in.text(),
            scrap_pct=self.scrap_pct_in.text(),
            scrap_rate=self.scrap_rate_in.text(),
            dumping_rate=self.dumping_rate_in.text(),
        )
        # each problem may name whose Conversion Factors row to go to
        problems = [(*p, None) for p in problems] + self._route_cf_problems()
        for level, title, message, turns_off, focus in problems:
            if message == CF_REQUIRED_MSG and self._cf_row_for("Carbon"):
                _, ask_unit = self._cf_row_for("Carbon")
                message = (f"Enter 1 {_unit_sym(unit)} = ? {_unit_sym(ask_unit)} under "
                           "Conversion Factors - carbon needs it.")
                focus = "Carbon"
            if level == "error":
                QMessageBox.critical(self, title, message)
                if focus:
                    self._focus_cf_row(focus)
                return
            reply = QMessageBox.warning(
                self, title, f"{message}\n\nContinue?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply == QMessageBox.No:
                if focus:
                    self._focus_cf_row(focus)
                return
            if turns_off == "carbon":
                self.carbon_chk.setChecked(False)
            elif turns_off == "eol":
                self.eol_chk.setChecked(False)

        if self.is_edit:
            self.accept()
        else:
            self.material_added.emit(self.get_values())

    def _reset_for_next(self, added_name: str = ""):
        success_color = get_token("success")
        self.save_btn.setText("✓ Added")
        self.save_btn.setEnabled(False)
        self.save_btn.setStyleSheet(
            f"QPushButton {{ background: {success_color}; color: #ffffff;}}"
        )

        def _restore():
            self.save_btn.setText("Add to Table")
            self.save_btn.setStyleSheet("")
            self.save_btn.setEnabled(True)
            self._clear_fields()
            self.name_in.setFocus()

        # The dialog as context: closing it within the pause cancels the
        # timer instead of touching deleted widgets.
        QTimer.singleShot(800, self, _restore)

    def _clear_fields(self):
        """Return every input to its new-dialog state (after Add to Table,
        or when the search category changes)."""
        prev_skip = self._skip_suggestions
        self._skip_suggestions = True
        # Clearing in code does not emit textEdited, so the DB-filled
        # values (ID, carbon, lock) must be reset here, not by the name box.
        # Units first: _reset_sor_state recomputes the conversion factor.
        self.unit_in.setCurrentIndex(self.unit_in.findData(_PLACEHOLDER))
        self.carbon_denom_cb.setCurrentIndex(
            self.carbon_denom_cb.findData(_PLACEHOLDER))
        for cb in self._eol_unit_cbs:
            cb.blockSignals(True)
            cb.setCurrentIndex(cb.findData(_PLACEHOLDER))
            cb.blockSignals(False)
        self._update_eol_rate_header()
        self._reset_sor_state()
        self.name_in.clear()
        self.qty_in.clear()
        self.carbon_src_in.clear()
        for w in self._eol_inputs:
            w.clear()
        self.carbon_chk.setChecked(False)
        self.eol_chk.setChecked(False)
        # The material unit is blank now, so _update_cf can't see a unit
        # change: drop the last material's answers here, or the next one
        # starts with its density.
        self._cf_answers.clear()
        self._cf_mat = None
        self._update_cf()
        self._skip_suggestions = prev_skip

    # ── Output ────────────────────────────────────────────────────────────

    def _source(self) -> tuple:
        """(meta source, source_db_key): where the material came from.
        Whether it was changed since is worked out from db_original when the
        report is made (material_flags.material_flag)."""
        action = self._db_original.get("action", "")
        raw_key = self._db_original.get("db_key", "")
        if action == "excel":
            return "excel", ""
        if action == "internal_db":
            return "db", raw_key
        if action == "custom_db":
            return "custom_db", raw_key.removeprefix("custom::")
        return "manual", ""

    def get_values(self) -> dict:
        """Return material data as {values, meta, state}.

        Consumed by:
          manager.add_material() / open_edit_dialog()
          material_emissions._open_emission_edit()
          end_of_life.main._open_end_of_life_edit()  (the End-of-life page)
          custom_material_db.save_material()
        """
        _raw_unit = self.unit_in.currentData() or ""
        actual_unit = "" if _raw_unit == _PLACEHOLDER else _raw_unit
        unit_to_si, _ = self._get_unit_info(actual_unit)

        carbon_on = self.carbon_chk.isChecked()
        eol_on = self.eol_chk.isChecked()

        source, source_db_key = self._source()

        _src_id   = self.id_in.text().strip() or None
        _rate_src = self.src_in.text().strip() or None
        _c_src    = self.carbon_src_in.text().strip() or None
        _em_text  = self.carbon_em_in.text().strip()
        _carbon_denom = self.carbon_denom_cb.currentData()

        return {
            "values": {
                "src_id": _src_id,
                "material_name": self.name_in.text().strip(),
                "quantity": float(self.qty_in.text() or 0),
                "unit": actual_unit,
                "unit_to_si": unit_to_si or 1.0,
                "rate": float(self.rate_in.text()) if self.rate_in.text().strip() else None,
                "rate_source": _rate_src,
                # carbon_emissions group: value in kgCO₂e per unit; cf = how many unit
                # in 1 material unit. None when carbon is off.
                "carbon_emissions": {
                    "value": float(_em_text) if _em_text else None,
                    "unit": (_carbon_denom
                             if _carbon_denom not in (_PLACEHOLDER, None, "") else None),
                    "cf": self._carbon_cf(),
                    "src": _c_src,
                } if carbon_on else None,
                **{
                    key: (_num(w.text()) if eol_on else None)  # "." alone is blank
                    for key, w in zip(_EOL_VALUE_KEYS, self._eol_inputs)
                },
            },
            "meta": {
                "source": source,
                "source_db_key": source_db_key,
                "db_original": self._db_original,
            },
            "state": {
                "included_in_carbon_emission": (
                    True if carbon_on
                    else (None if not self._sor_carbon_available else False)
                ),
                "included_in_end_of_life": eol_on,
                "allow_edit_checked": self._allow_edit_chk.isChecked(),
            },
        }

    # ── Window close / Escape ─────────────────────────────────────────────

    def closeEvent(self, event):
        """X button on the title bar - always treated as Cancel."""
        self.reject()
        event.accept()

    def keyPressEvent(self, event):
        """Escape → Cancel. Enter/Return → trigger the default button only if
        focus is not on a text field (prevents accidental submission)."""
        if event.key() == Qt.Key_Escape:
            self.reject()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            focused = self.focusWidget()
            if isinstance(focused, QLineEdit):
                event.ignore()  # let the line-edit handle it, don't submit
            else:
                self.save_btn.click()
        else:
            super().keyPressEvent(event)


