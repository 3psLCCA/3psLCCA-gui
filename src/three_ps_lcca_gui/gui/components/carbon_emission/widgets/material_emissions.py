from three_ps_lcca_gui.gui.themes import get_token
from three_ps_lcca_gui.gui._CONFIG import LOG_DATA_UPDATES
from three_ps_lcca_gui.gui.theme import SP1, SP2, SP3, SP4, FS_MD, FS_SECTION, FW_BOLD
from three_ps_lcca_gui.gui.styles import font
from .transport_emissions import _named_label, _stat_grid
from ...structure.widgets.material_dialog import MaterialDialog
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QFrame,
    QScrollArea,
    QToolTip,
    QStyleOptionViewItem,
)
from PySide6.QtCore import Qt, QTimer, QEvent, QModelIndex
import datetime
import json
import time

from ...utils.unit_resolver import carbon_cf
from ...utils.carbon_status import (
    REASON_INCOMPLETE,
    REASON_SUSPICIOUS,
    BLANK,
    carbon_group,
    carbon_reason,
    cf_missing,
    conversion_key,
)
from ...utils.definitions import UNIT_DISPLAY
from ...utils.common_requested_data import get_chunk, get_currency, get_unit_system
from ...utils.display_format import fmt, fmt_comma
from ...utils.icons import make_icon
from ...utils.table_widgets import (
    GroupedHeaderView,
    BaseActionDelegate,
    TooltipTableMixin,
    TableCard,
    fit_to_contents,
)
from three_ps_lcca_gui.gui.assets.themes.column_style import (
    apply_column_style,
    pin_last_column,
    pinned_view,
    refit,
)

# rebuild log: prints only with LOG_DATA_UPDATES on (_CONFIG.py)
_dev_log = print if LOG_DATA_UPDATES else (lambda *a, **k: None)


def _fmt_unit(code: str) -> str:
    """Convert raw unit code to display symbol."""
    return UNIT_DISPLAY.get(code.lower(), code) if code else code


def _fmt_carbon_unit(carbon_unit: str) -> str:
    """Normalize stored carbon_unit: fix CO2e subscript and unit symbols."""
    if not carbon_unit:
        return ""
    unit = carbon_unit.replace("CO2e", "CO₂e")
    if "/" in unit:
        prefix, denom = unit.rsplit("/", 1)
        return f"{prefix}/{_fmt_unit(denom.strip())}"
    return unit


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CHUNKS = [
    ("str_foundation", "Foundation"),
    ("str_sub_structure", "Sub-Structure"),
    ("str_super_structure", "Super-Structure"),
    ("str_misc", "Misc"),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------




def _carbon_label(v: dict) -> str:
    """Display unit of the emission factor, e.g. kgCO₂e/m³ ("" when no unit)."""
    unit = carbon_group(v).get("unit")
    return _fmt_carbon_unit(f"kgCO₂e/{unit}") if unit else ""


def _num(raw):
    """Float value of a stored field, or None when blank or not a number."""
    if raw in BLANK:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _item_name(v: dict) -> str:
    return (v.get("material_name") or "").strip() or "(unnamed material)"


def _names(names: list, limit: int = 3) -> str:
    """'A', 'A, B', or 'A, B, C and 2 more' for warning text."""
    if len(names) <= limit:
        return ", ".join(names)
    return f"{', '.join(names[:limit])} and {len(names) - limit} more"


def _excluded(names: list) -> str:
    return "it is excluded from the calculation" if len(names) == 1 else "these are excluded from the calculation"


def _issues(result: dict) -> dict:
    """Material names grouped by what is wrong with them, from _compute()."""
    iss = {k: [] for k in ("ef_missing", "cf_missing", "no_unit", "mismatch", "manual",
                           "zero", "neg_ef", "neg_qty")}
    # Excluded items, by what actually keeps them out
    for _cat, _ci, _cn, _idx, item, reason in result["excluded_items"]:
        v = item.get("values", {})
        name = _item_name(v)
        if reason == REASON_INCOMPLETE:
            if cf_missing(v):
                iss["cf_missing"].append(name)
            if not _num(carbon_group(v).get("value")):
                iss["ef_missing"].append(name)
        elif reason == REASON_SUSPICIOUS:
            if not (carbon_group(v).get("unit") or "").strip():
                iss["no_unit"].append(name)
            else:
                iss["mismatch"].append(name)
        else:
            iss["manual"].append(name)
    # Included items whose numbers look wrong
    for _cat, _ci, _cn, _idx, item, carbon in result["included_items"]:
        v = item.get("values", {})
        name = _item_name(v)
        if (_num(carbon_group(v).get("value")) or 0) < 0:
            iss["neg_ef"].append(name)
        qty = _num(v.get("quantity"))
        if qty is not None and qty < 0:
            iss["neg_qty"].append(name)
        if carbon == 0:
            iss["zero"].append(name)
    iss["all_manual"] = (result["total_count"] > 0 and not result["included_items"]
                         and len(iss["manual"]) == result["total_count"])
    return iss


def calc_carbon(item: dict) -> float:
    """Carbon = quantity × carbon's cf × carbon_emissions.value"""
    v = item.get("values", {})
    try:
        return (
            float(v.get("quantity") or 0)
            * (carbon_cf(v) or 0)
            * float(carbon_group(v).get("value") or 0)
        )
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------------------
# Action column constants
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# Action column delegate
# ---------------------------------------------------------------------------


class _CarbonActionDelegate(BaseActionDelegate):
    """Paints circular icon buttons in the carbon table action column.

    Per-row data is stored in the action item's Qt.UserRole as a dict:
        {"btns": ["edit", "exclude"], "chunk_id": ..., "comp_name": ...,
         "idx": ...}
    """

    _ICON_CFG = {
        "edit": (None, (46, 204, 113), "Edit emission factor"),
        "exclude": (get_token("danger"), (231, 76, 60), "Exclude from calculation"),
        "include": (get_token("success"), (46, 204, 113), "Include in calculation"),
    }

    def __init__(self, table, handler):
        super().__init__(table)
        self._handler = handler  # MaterialEmissions instance
        self._icons = {
            key: (make_icon(key, color=color), hover_rgb, tooltip)
            for key, (color, hover_rgb, tooltip) in self._ICON_CFG.items()
        }

    def _raw_row_data(self, row) -> dict | None:
        item = self._table.item(row, self._action_col())
        return item.data(Qt.UserRole) if item else None

    def _get_btns_for_row(self, row) -> list[tuple]:
        data = self._raw_row_data(row)
        if not data:
            return []
        return [self._icons[key] for key in data.get("btns", [])]

    def editorEvent(self, event, model, option, index):
        if self._frozen:
            return False
        if event.type() == QEvent.MouseButtonRelease:
            data = self._raw_row_data(index.row())
            if not data:
                return False
            btn_keys = data.get("btns", [])
            rects = self._btn_rects(option.rect, len(btn_keys))
            for i, key in enumerate(btn_keys):
                if rects[i].contains(event.pos()):
                    ci, cn, idx = data["chunk_id"], data["comp_name"], data["idx"]
                    if key == "edit":
                        self._handler._open_emission_edit(ci, cn, idx)
                    elif key == "exclude":
                        self._handler._toggle_inclusion(ci, cn, idx, False)
                    elif key == "include":
                        self._handler._toggle_inclusion(ci, cn, idx, True)
                    return True
        return False


# ---------------------------------------------------------------------------
# Carbon Table Widget
# ---------------------------------------------------------------------------


class CarbonTable(TooltipTableMixin, QTableWidget):
    _L = Qt.AlignLeft | Qt.AlignVCenter
    _R = Qt.AlignRight | Qt.AlignVCenter

    # Cols 2-3 → "Quantity" group;  cols 5-6 → "Emission" group
    _GROUPS = [(2, 2, "Quantity"), (5, 2, "Emission")]

    _C = Qt.AlignCenter | Qt.AlignVCenter

    INCLUDED_HEADERS = [
        ("Category", _L),  # 0
        ("Material", _L),  # 1
        ("Value", _C),  # 2  ┐ Quantity group (sub-col → center)
        ("Unit", _C),  # 3  ┘
        ("Conversion\nFactor", _R),  # 4
        ("Value", _C),  # 5  ┐ Emission group (sub-col → center)
        ("Unit", _C),  # 6  ┘
        ("Total Emissions\n(kgCO₂e)", _R),  # 7
        ("Action", _C),  # 8  buttons, pinned to the right edge
    ]
    EXCLUDED_HEADERS = [
        ("Category", _L),  # 0
        ("Material", _L),  # 1
        ("Value", _C),  # 2  ┐ Quantity group (sub-col → center)
        ("Unit", _C),  # 3  ┘
        ("Conversion\nFactor", _R),  # 4
        ("Value", _C),  # 5  ┐ Emission group (sub-col → center)
        ("Unit", _C),  # 6  ┘
        ("Reason", _L),  # 7
        ("Action", _C),  # 8  buttons, pinned to the right edge
    ]

    def __init__(self, is_included: bool, handler, parent=None):
        super().__init__(parent)
        self.is_included = is_included

        # Install grouped header before setting column count
        self.setHorizontalHeader(GroupedHeaderView(groups=self._GROUPS))

        headers = self.INCLUDED_HEADERS if is_included else self.EXCLUDED_HEADERS
        self.setColumnCount(len(headers))
        for col, (label, align) in enumerate(headers):
            item = QTableWidgetItem(label)
            item.setTextAlignment(align)
            self.setHorizontalHeaderItem(col, item)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionMode(QTableWidget.NoSelection)
        self.setTextElideMode(Qt.ElideNone)
        self.verticalHeader().setVisible(False)
        fit_to_contents(self)  # every row shows; the page scrolls down

        # Action buttons: paint and handle clicks in the last column
        self.action_delegate = _CarbonActionDelegate(self, handler)
        self.setItemDelegateForColumn(len(headers) - 1, self.action_delegate)
        btn_h = self.action_delegate.sizeHint(QStyleOptionViewItem(), QModelIndex()).height()
        self.verticalHeader().setMinimumSectionSize(btn_h)  # rows fit the buttons

        # widths from the header labels (assets/themes/column_style.py); the
        # sub-columns are both labelled "Value"/"Unit", so say which is which.
        # The table scrolls sideways itself, with Action pinned to its right edge.
        apply_column_style(self, {2: "quantity", 5: "carbon", 6: "carbon_unit"})
        pin_last_column(self)
        self.action_delegate.track(pinned_view(self))

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:
            index = self.indexAt(event.pos())
            action_col = self.columnCount() - 1
            if index.isValid() and index.column() != action_col:
                item = self.item(index.row(), index.column())
                if item and item.text():
                    QToolTip.showText(event.globalPos(), item.text())
                    return True
            QToolTip.hideText()
        return super().viewportEvent(event)

    def update_height(self):
        """Re-fit columns, rows and the pinned Action column to the rows now."""
        refit(self)
        self.updateGeometry()

    def clear_rows(self):
        self.setRowCount(0)
        self.update_height()


# ---------------------------------------------------------------------------
# MaterialEmissions
# ---------------------------------------------------------------------------


class MaterialEmissions(QWidget):
    def __init__(self, controller=None):
        super().__init__()
        self.controller = controller
        self._frozen = False
        self._shown_data = None  # data the table was last built from; None = rebuild on next show
        if controller and hasattr(controller, "project_loaded"):
            controller.project_loaded.connect(self._on_project_reloaded)
        if controller and hasattr(controller, "chunk_updated"):
            _STRUCTURE_CHUNKS = {"str_foundation", "str_sub_structure", "str_super_structure", "str_misc"}
            controller.chunk_updated.connect(
                lambda name: self._on_structure_changed(name) if name in _STRUCTURE_CHUNKS else None
            )

        # Outer layout holds only the scroll area, so growing tables never
        # overlap sibling widgets - the scroll area absorbs all extra height.
        outer_layout = QVBoxLayout(self)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # as on Transportation: keep the scrollbar's room so width stays put
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)

        container = QWidget()
        main_layout = QVBoxLayout(container)
        main_layout.setSpacing(SP4)

        # Heading row and category totals card, as on Transportation
        # (same helpers and #transportSummary style)
        head = QHBoxLayout()
        head.setContentsMargins(SP1, SP2, SP1, SP1)
        head.setSpacing(SP3)
        title = QLabel("Materials")
        title.setFont(font(FS_SECTION, FW_BOLD))
        self.count_lbl = _named_label("", "statLabel")
        self.count_lbl.setFont(font(FS_MD))
        self.total_lbl = QLabel("- kgCO₂e")
        self.total_lbl.setFont(font(FS_SECTION, FW_BOLD))
        head.addWidget(title, 0, Qt.AlignBottom)
        head.addWidget(self.count_lbl, 0, Qt.AlignBottom)
        head.addStretch()
        head.addWidget(self.total_lbl, 0, Qt.AlignBottom)
        main_layout.addLayout(head)

        summary = QFrame()
        summary.setObjectName("transportSummary")
        summary_layout = QVBoxLayout(summary)
        summary_layout.setContentsMargins(SP4, SP3, SP4, SP3)
        cats, (self.foundation_lbl, self.sub_lbl, self.super_lbl, self.misc_lbl) = _stat_grid([
            ("Foundation", "- kgCO₂e"),
            ("Sub-Structure", "- kgCO₂e"),
            ("Super-Structure", "- kgCO₂e"),
            ("Misc", "- kgCO₂e"),
        ])
        summary_layout.addLayout(cats)
        main_layout.addWidget(summary)

        # ── Included Section ─────────────────────────────────────────────
        self.included_table = CarbonTable(is_included=True, handler=self)
        self._included_action = self.included_table.action_delegate
        # card: title and row count above the table
        included_card = TableCard(self.included_table, "Included in Carbon Emissions Calculation")
        included_card.count_rows()
        main_layout.addWidget(included_card)

        # ── Excluded Section ─────────────────────────────────────────────
        self.excluded_table = CarbonTable(is_included=False, handler=self)
        self._excluded_action = self.excluded_table.action_delegate
        # card: title and row count above the table
        excluded_card = TableCard(self.excluded_table, "Excluded from Carbon Emissions Calculation")
        excluded_card.count_rows()
        main_layout.addWidget(excluded_card)
        main_layout.addStretch()

        scroll.setWidget(container)
        outer_layout.addWidget(scroll)


    def on_refresh(self):
        if not self.controller or not getattr(self.controller, "engine", None):
            return
        if LOG_DATA_UPDATES:  # DEBUG rebuild log
            _t0 = time.perf_counter()
            QTimer.singleShot(0, lambda: _dev_log(
                f"[Material Emissions] rebuilt in {(time.perf_counter() - _t0) * 1000:.0f} ms"))

        result = self._compute()
        self._populate_included(result["included_items"])
        self._populate_excluded(result["excluded_items"])
        self._update_summary(result["total_carbon"], result["included_count"],
                             result["total_count"], result["cat_totals"])
        self._shown_data = self._data_snapshot()

    def _populate_included(self, items):
        t = self.included_table
        t.setUpdatesEnabled(False)
        t.clear_rows()
        for category, chunk_id, comp_name, idx, item, carbon in items:
            v = item.get("values", {})
            row = t.rowCount()
            t.insertRow(row)

            def _ri(text):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                return it

            t.setItem(row, 0, QTableWidgetItem(category))
            t.setItem(row, 1, QTableWidgetItem(v.get("material_name", "")))
            t.setItem(row, 2, _ri(fmt(v.get("quantity", 0))))
            t.setItem(row, 3, QTableWidgetItem(_fmt_unit(v.get("unit", ""))))
            _cf_raw = carbon_cf(v)
            t.setItem(row, 4, _ri(fmt(_cf_raw) if _cf_raw not in BLANK else "-"))
            t.setItem(row, 5, _ri(fmt(carbon_group(v).get("value"))))
            t.setItem(
                row, 6, QTableWidgetItem(_carbon_label(v))
            )

            carbon_item = QTableWidgetItem(fmt(carbon))
            carbon_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            t.setItem(row, 7, carbon_item)

            action_item = QTableWidgetItem()
            action_item.setData(
                Qt.UserRole,
                {
                    "btns": ["edit", "exclude"],
                    "chunk_id": chunk_id,
                    "comp_name": comp_name,
                    "idx": idx,
                },
            )
            action_item.setFlags(Qt.ItemIsEnabled)
            t.setItem(row, 8, action_item)

        t.update_height()
        t.setUpdatesEnabled(True)

    def _populate_excluded(self, items):
        t = self.excluded_table
        t.setUpdatesEnabled(False)
        t.clear_rows()
        for category, chunk_id, comp_name, idx, item, reason in items:
            v = item.get("values", {})
            row = t.rowCount()
            t.insertRow(row)

            def _ri(text):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                return it

            t.setItem(row, 0, QTableWidgetItem(category))
            t.setItem(row, 1, QTableWidgetItem(v.get("material_name", "")))
            t.setItem(row, 2, _ri(fmt(v.get("quantity", 0))))
            t.setItem(row, 3, QTableWidgetItem(_fmt_unit(v.get("unit", ""))))
            _cf_raw = carbon_cf(v)
            t.setItem(row, 4, _ri(fmt(_cf_raw) if _cf_raw not in BLANK else "-"))
            t.setItem(row, 5, _ri(fmt(carbon_group(v).get("value"))))
            t.setItem(
                row, 6, QTableWidgetItem(_carbon_label(v))
            )
            t.setItem(row, 7, QTableWidgetItem(reason))

            # no row colour: being in the Excluded table and the Reason column say it
            if reason in [REASON_INCOMPLETE, REASON_SUSPICIOUS]:
                btn_keys = ["edit"]
            else:
                btn_keys = ["edit", "include"]

            action_item = QTableWidgetItem()
            action_item.setData(
                Qt.UserRole,
                {
                    "btns": btn_keys,
                    "chunk_id": chunk_id,
                    "comp_name": comp_name,
                    "idx": idx,
                },
            )
            action_item.setFlags(Qt.ItemIsEnabled)
            t.setItem(row, 8, action_item)
        t.update_height()
        t.setUpdatesEnabled(True)

    def _update_summary(
        self, total: float, included: int, total_count: int, cat_totals: dict
    ):
        self.total_lbl.setText(f"{fmt_comma(total)} kgCO₂e")
        self.count_lbl.setText(f"{included} of {total_count} items included")
        for lbl, cat in (
            (self.foundation_lbl, "Foundation"),
            (self.sub_lbl, "Sub-Structure"),
            (self.super_lbl, "Super-Structure"),
            (self.misc_lbl, "Misc"),
        ):
            lbl.setText(f"{fmt_comma(cat_totals.get(cat, 0))} kgCO₂e")

    def _toggle_inclusion(
        self, chunk_id: str, comp_name: str, data_index: int, include: bool
    ):
        data = get_chunk(self.controller, chunk_id)
        if comp_name in data and data_index < len(data[comp_name]):
            data[comp_name][data_index]["state"]["included_in_carbon_emission"] = include
            # chunk_updated rebuilds this page (queued, after the click) and tells the others
            self.controller.save_chunk_data(chunk_id, data)

    def _open_emission_edit(self, chunk_id: str, comp_name: str, data_index: int):
        # read fresh, before and after the dialog: the item may have changed
        # since the table was built
        data = get_chunk(self.controller, chunk_id)
        if comp_name not in data or data_index >= len(data[comp_name]):
            return
        dialog = MaterialDialog(comp_name, parent=self, data=data[comp_name][data_index],
                                emissions_only=True,
                                currency=get_currency(self.controller),
                                unit_system=get_unit_system(self.controller))
        if dialog.exec():
            vals = dialog.get_values()
            v_vals = vals.get("values", {})
            data = get_chunk(self.controller, chunk_id)
            if comp_name not in data or data_index >= len(data[comp_name]):
                return
            target = data[comp_name][data_index]
            target["values"]["carbon_emissions"] = v_vals.get("carbon_emissions")
            # the conversion factors are shared with End-of-life (one answer per
            # kind of unit); the dialog keeps End-of-life's answers in them
            target["values"]["cf"] = v_vals.get("cf")
            target["state"]["included_in_carbon_emission"] = vals.get("state", {}).get(
                "included_in_carbon_emission", True
            )
            # the user checked this conversion: it holds while units and factor stay as now
            target["state"]["carbon_conversion_confirmed"] = conversion_key(target["values"])
            target["meta"]["modified_on"] = datetime.datetime.now().isoformat()
            self.controller.save_chunk_data(chunk_id, data)

    def _compute(self) -> dict:
        """
        Core calculation logic shared by on_refresh(), validate(), and get_data().
        Returns raw computed data without touching any UI.
        """
        cat_totals = {label: 0.0 for _, label in CHUNKS}
        included_items = []
        excluded_items = []
        total_carbon = 0.0
        total_count = 0
        included_count = 0

        if not self.controller or not getattr(self.controller, "engine", None):
            return {
                "total_carbon": 0.0,
                "cat_totals": cat_totals,
                "included_count": 0,
                "total_count": 0,
                "included_items": [],
                "excluded_items": [],
            }

        for chunk_id, category in CHUNKS:
            data = get_chunk(self.controller, chunk_id)
            for comp_name, items in data.items():
                for idx, item in enumerate(items):
                    if item.get("state", {}).get("in_trash", False):
                        continue
                    total_count += 1
                    # read only: the reason is worked out here, nothing is saved
                    reason = carbon_reason(item)
                    if not reason:
                        included_count += 1
                        carbon = calc_carbon(item)
                        total_carbon += carbon
                        cat_totals[category] += carbon
                        included_items.append(
                            (category, chunk_id, comp_name, idx, item, carbon)
                        )
                    else:
                        excluded_items.append(
                            (category, chunk_id, comp_name, idx, item, reason)
                        )

        return {
            "total_carbon": total_carbon,
            "cat_totals": cat_totals,
            "included_count": included_count,
            "total_count": total_count,
            "included_items": included_items,
            "excluded_items": excluded_items,
        }

    def validate(self) -> dict:
        result = self._compute()
        warnings = []

        if result["total_count"] == 0:
            warnings.append(
                "No materials are available for emission calculations - "
                "add material entries in the Construction Works Data section first"
            )
            return {"errors": [], "warnings": warnings}

        iss = _issues(result)
        ef_missing, cf_missing, no_unit, mismatch = iss["ef_missing"], iss["cf_missing"], iss["no_unit"], iss["mismatch"]
        zero, neg_ef, neg_qty = iss["zero"], iss["neg_ef"], iss["neg_qty"]

        if iss["all_manual"]:
            n = result["total_count"]
            warnings.append(
                f"All {n} material{'s are' if n != 1 else ' is'} excluded from the calculation, "
                "so material emission is 0 kgCO\u2082e - please verify"
            )
        if ef_missing:
            warnings.append(
                f"Emission factor is missing or 0 for {_names(ef_missing)} - "
                f"{_excluded(ef_missing)}; set it with the Edit button"
            )
        if cf_missing:
            warnings.append(
                f"Conversion factor is missing for {_names(cf_missing)} - "
                f"{_excluded(cf_missing)}; set it with the Edit button"
            )
        if no_unit:
            warnings.append(
                f"Carbon unit is missing for {_names(no_unit)} - "
                f"{_excluded(no_unit)}; set it with the Edit button"
            )
        if mismatch:
            warnings.append(
                f"Conversion factor does not match the material unit and the emission factor unit "
                f"for {_names(mismatch)} - {_excluded(mismatch)} until it is checked with the Edit button"
            )
        if zero:
            warnings.append(
                f"{_names(zero)} add{'s' if len(zero) == 1 else ''} 0 kgCO\u2082e - "
                "quantity is 0 or not a number; please verify it in the Construction Works Data section"
            )
        if neg_ef:
            warnings.append(
                f"Emission factor is negative for {_names(neg_ef)} - please verify the value"
            )
        if neg_qty:
            warnings.append(
                f"Quantity is negative for {_names(neg_qty)} - "
                "please verify it in the Construction Works Data section"
            )
        if result["total_carbon"] < 0:
            warnings.append(
                f"Total material emission is negative ({fmt_comma(result['total_carbon'])} kgCO\u2082e) "
                "- please verify the values"
            )

        return {"errors": [], "warnings": warnings}


    def get_data(self) -> dict:
        result = self._compute()
        return {
            "chunk": "material_emissions_data",
            "data": {
                "total_kgCO2e": result["total_carbon"],
                "included_count": result["included_count"],
                "total_count": result["total_count"],
                "cat_totals": result["cat_totals"],
            },
        }

    def freeze(self, frozen: bool = True):
        self._frozen = frozen
        self._included_action.set_frozen(frozen)
        self._excluded_action.set_frozen(frozen)

    def _data_snapshot(self) -> str:
        """Everything this page shows, as one string, to tell whether it changed while hidden."""
        if not self.controller or not getattr(self.controller, "engine", None):
            return ""
        return json.dumps([[get_chunk(self.controller, c) for c, _ in CHUNKS]], default=str)

    def _on_structure_changed(self, name):
        # Hidden: skip; showEvent rebuilds if the data differs from what the table was built from
        if self.isVisible():
            _dev_log(f"[Material Emissions] {name} changed -> check queued")  # DEBUG rebuild log
            QTimer.singleShot(0, self._refresh_if_changed)

    def _refresh_if_changed(self):
        """Rebuild only when the data differs from what the tables were built from."""
        if self._shown_data is None or self._data_snapshot() != self._shown_data:
            _dev_log("[Material Emissions] data changed, rebuild")  # DEBUG rebuild log
            self.on_refresh()
        else:
            _dev_log("[Material Emissions] no change, kept")  # DEBUG rebuild log

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_if_changed()

    def _on_project_reloaded(self):
        _dev_log("[Material Emissions] project loaded")  # DEBUG rebuild log
        self._shown_data = None
        if self.isVisible():
            self.on_refresh()