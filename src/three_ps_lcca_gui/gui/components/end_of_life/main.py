# 2026-12-21: Demolition and disposal (Demolition page) is taking the bridge down
# and clearing the site. Dumping here is a separate step, not a double count: the
# municipal corporation takes the material to the dumping yard.
# Reuse, scrap and dumping carry no carbon emissions for now: core gets 0 kgCO2e
# for them, so this page, the final table and the output page show no carbon for
# them.
from three_ps_lcca_gui.gui.themes import get_token
from three_ps_lcca_gui.gui._CONFIG import LOG_DATA_UPDATES
from three_ps_lcca_gui.gui.theme import SP1, SP2, SP3, SP4, FS_MD, FS_SECTION, FW_BOLD
from three_ps_lcca_gui.gui.styles import font
from ..carbon_emission.widgets.transport_emissions import _named_label, _stat_grid
from three_ps_lcca_gui.gui.assets.themes.column_style import (
    apply_column_style,
    pin_last_column,
    pinned_view,
    refit,
)
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QCheckBox,
    QWidgetAction,
    QTableWidget,
    QTableWidgetItem,
    QFrame,
    QScrollArea,
    QToolTip,
    QStyleOptionViewItem,
)
from PySide6.QtCore import Qt, QTimer, QEvent, QModelIndex

import json
import time
import datetime

from ..structure.widgets.material_dialog import (
    EOL_ROUTES,
    MaterialDialog,
    _cf_text,
    _field_text,
    _num,
    eol_problems,
    eol_shares,
)
from ..utils.definitions import UNIT_DISPLAY
from ..utils.display_format import fmt, fmt_comma
from ..utils.icons import make_icon
from ..utils.table_widgets import (
    GroupedHeaderView,
    BaseActionDelegate,
    TooltipTableMixin,
    TableCard,
    fit_to_contents,
)
from ..utils.unit_resolver import cf_answers, cf_for_unit, eol_fields

# rebuild log: prints only with LOG_DATA_UPDATES on (_CONFIG.py)
_dev_log = print if LOG_DATA_UPDATES else (lambda *a, **k: None)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CHUNKS = [
    ("str_foundation", "Foundation"),
    ("str_sub_structure", "Sub-Structure"),
    ("str_super_structure", "Super-Structure"),
    ("str_misc", "Misc"),
]


REASON_INCOMPLETE = "Incomplete Data"
REASON_EXCLUDED   = "Manually Excluded"

# Each route's sub-columns: (kind, header label, column-width id). Dumping's
# value is a cost. "value" is in the Included table only.
_ROUTE_COLS = (
    ("pct", "Share\n(%)", "percent"),
    ("rate", "Rate", "rate"),
    ("unit", "Unit", "unit"),
    ("cf", "Conversion\nFactor", "factor"),
    ("value", "Value", "amount"),
)

# The ⋮ menu's items: each kind of column, then each route. Material and
# Action have no kind: they are always shown.
_KIND_ITEMS = (
    ("category", "Category"),
    ("quantity", "Quantity"),
    ("pct", "Share (%)"),
    ("rate", "Rates"),
    ("unit", "Units"),
    ("cf", "Conversion factors"),
    ("value", "Values"),
    ("reason", "Reason"),
)


# ---------------------------------------------------------------------------
# End-of-life of one material
# ---------------------------------------------------------------------------


def _fmt_unit(code: str) -> str:
    return UNIT_DISPLAY.get(code.lower(), code) if code else code


def is_eol_complete(v: dict) -> bool:
    """End-of-life can be counted: it was entered, the quantity is above 0,
    the dialog's End-of-life rules leave nothing incomplete (eol_problems, on
    the rates as typed, as in the dialog), and every route that adds something
    (share above 0, rate not 0 - it may be negative) has its conversion
    factor - the dialog's own rule (_route_cf_problems)."""
    routes = v.get("end_of_life")
    if not routes or (_num(v.get("quantity")) or 0) <= 0:
        return False
    fields = eol_fields(v)  # rates per the material unit; None when not convertible
    typed = {f"{key}_rate": (routes.get(key) or {}).get("rate") for key, _ in EOL_ROUTES}
    shares = eol_shares(fields["reuse_pct"], fields["scrap_pct"])
    if any(shares[key] > 0 and _num(typed[f"{key}_rate"]) and fields[f"{key}_rate"] is None
           for key, _ in EOL_ROUTES):
        return False
    return not any(level == "error" or incomplete
                   for level, _title, _msg, incomplete in eol_problems(**{**fields, **typed}))


def eol_routes(v: dict) -> dict:
    """{route: {pct, rate, unit, cf, amount}}: each route's share (%), rate
    and unit as saved, the conversion factor to its unit, and its amount
    (quantity x share x rate per material unit). {} when no End-of-life."""
    routes = v.get("end_of_life")
    if not routes:
        return {}
    fields = eol_fields(v)
    shares = eol_shares(fields["reuse_pct"], fields["scrap_pct"])
    qty = _num(v.get("quantity")) or 0.0
    mat = v.get("unit") or ""
    out = {}
    for key, _ in EOL_ROUTES:
        r = routes.get(key) or {}
        unit = r.get("unit") or mat
        out[key] = {
            "pct": shares[key],
            "rate": _num(r.get("rate")),
            "unit": unit,
            "cf": cf_for_unit(mat, unit, cf_answers(v)) if mat else None,
            "amount": qty * shares[key] / 100 * (fields[f"{key}_rate"] or 0.0),
        }
    return out


# ---------------------------------------------------------------------------
# Action column delegate
# ---------------------------------------------------------------------------


class _EndOfLifeActionDelegate(BaseActionDelegate):
    """Paints circular icon buttons in the end-of-life table action column.

    Per-row data stored in the action item's Qt.UserRole as a dict:
        {"btns": ["edit", "exclude"], "chunk_id": ..., "comp_name": ...,
         "idx": ..., "item": ...}
    """

    _ICON_CFG = {
        "edit": (None, (46, 204, 113), "Edit"),
        "exclude": (get_token("danger"), (231, 76, 60), "Exclude from calculation"),
        "include": (get_token("success"), (46, 204, 113), "Include in calculation"),
    }

    def __init__(self, table, handler):
        super().__init__(table)
        self._handler = handler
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
                    ci, cn, idx, it = (
                        data["chunk_id"],
                        data["comp_name"],
                        data["idx"],
                        data["item"],
                    )
                    if key == "edit":
                        self._handler._open_end_of_life_edit(ci, cn, idx, it)
                    elif key == "exclude":
                        self._handler._toggle_inclusion(ci, cn, idx, False)
                    elif key == "include":
                        self._handler._toggle_inclusion(ci, cn, idx, True)
                    return True
        return False


# ---------------------------------------------------------------------------
# End-of-life Table
# ---------------------------------------------------------------------------


class EndOfLifeTable(TooltipTableMixin, QTableWidget):
    _L = Qt.AlignLeft | Qt.AlignVCenter
    _R = Qt.AlignRight | Qt.AlignVCenter
    _C = Qt.AlignCenter

    def __init__(self, is_included: bool, handler, parent=None):
        super().__init__(parent)
        self.is_included = is_included

        # (label, header alignment, kind, route, column-width id); a column
        # shows while its kind and its route are both on (see show_columns)
        cols = [
            ("Category", self._L, "category", None, "component"),
            ("Material", self._L, None, None, "name"),
            ("Value", self._C, "quantity", None, "quantity"),  # ┐ Quantity group
            ("Unit", self._C, "unit", None, "unit"),           # ┘
        ]
        groups = [(2, 2, "Quantity")]
        for key, label in EOL_ROUTES:
            first = len(cols)
            for kind, text, col_id in _ROUTE_COLS:
                if kind == "value" and not is_included:
                    continue
                if kind == "value" and key == "dumping":
                    text = "Cost"
                cols.append((text, self._C, kind, key, col_id))
            groups.append((first, len(cols) - first, label))
        if not is_included:
            cols.append(("Reason", self._L, "reason", None, "note"))
        cols.append(("Action", self._C, None, None, "action"))  # buttons, pinned right
        self.columns = cols

        self.setHorizontalHeader(GroupedHeaderView(groups=groups))
        self.setColumnCount(len(cols))
        for col, (label, align, *_rest) in enumerate(cols):
            item = QTableWidgetItem(label)
            item.setTextAlignment(align)
            self.setHorizontalHeaderItem(col, item)

        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionMode(QTableWidget.NoSelection)
        self.setTextElideMode(Qt.ElideNone)
        self.verticalHeader().setVisible(False)
        fit_to_contents(self)  # every row shows; the page scrolls down

        # Action buttons: paint and handle clicks in the last column
        self.action_delegate = _EndOfLifeActionDelegate(self, handler)
        self.setItemDelegateForColumn(len(cols) - 1, self.action_delegate)
        btn_h = self.action_delegate.sizeHint(QStyleOptionViewItem(), QModelIndex()).height()
        self.verticalHeader().setMinimumSectionSize(btn_h)  # rows fit the buttons

        # widths by column id (assets/themes/column_style.py): the labels repeat
        # across routes, so every column gets its id. Material takes the spare
        # width; the table scrolls sideways itself, with Action pinned right.
        apply_column_style(self, {col: c[4] for col, c in enumerate(cols)})
        pin_last_column(self)
        self.action_delegate.track(pinned_view(self))

    def kinds(self) -> list[str]:
        """The kinds of column this table has, for its ⋮ menu."""
        have = {c[2] for c in self.columns}
        return [kind for kind, _ in _KIND_ITEMS if kind in have]

    def show_columns(self, kinds: set, routes: set):
        """Show the columns whose kind and route are both on; Material and Action always."""
        for col, (_label, _align, kind, route, _id) in enumerate(self.columns):
            hidden = (kind is not None and kind not in kinds) or (route is not None and route not in routes)
            self.setColumnHidden(col, hidden)
        self.update_height()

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

    def add_row(self, category: str, v: dict, routes: dict, reason: str, action: dict):
        """One material: its cells in column order, then the action buttons."""
        row = self.rowCount()
        self.insertRow(row)
        for col, (_label, _align, kind, route, _id) in enumerate(self.columns[:-1]):
            r = routes.get(route) or {}
            if kind == "category":
                text, align = category, self._L
            elif kind is None:
                text, align = v.get("material_name", ""), self._L
            elif kind == "quantity":
                text, align = fmt(v.get("quantity")), self._R
            elif kind == "unit":
                text = _fmt_unit((r.get("unit") if route else v.get("unit")) or "") or "-"
                align = self._C
            elif kind == "pct":
                text, align = (f"{_field_text(r['pct'])}%" if r else "-"), self._R  # as entered
            elif kind in ("rate", "value"):  # money
                text, align = fmt_comma(r.get("amount" if kind == "value" else "rate")), self._R
            elif kind == "reason":
                text, align = reason, self._L
            else:  # cf, in full: 0.001 must not show as 0.00
                text, align = (_cf_text(r["cf"]) if r.get("cf") is not None else "-"), self._R
            item = QTableWidgetItem(text)
            item.setTextAlignment(align)
            self.setItem(row, col, item)
        action_item = QTableWidgetItem()
        action_item.setData(Qt.UserRole, action)
        action_item.setFlags(Qt.ItemIsEnabled)
        self.setItem(row, self.columnCount() - 1, action_item)


def _column_menu(card: TableCard, table: EndOfLifeTable):
    """The card's ⋮ menu: tick which kinds of column and which routes show.
    Each item is the app's QCheckBox, so ticking keeps the menu open; Escape or
    a click outside closes it. "Select all" ticks every item, or unticks them all
    when all are ticked. All start ticked; the choice lasts for the session."""
    menu = QMenu(card)
    menu.setObjectName("cardMenu")  # look: QMenu#cardMenu in main.qss

    def add_box(text):
        box = QCheckBox(text)
        box.setChecked(True)
        act = QWidgetAction(menu)
        act.setDefaultWidget(box)
        menu.addAction(act)
        return box

    all_box = add_box("Select all")
    all_box.setTristate(True)  # partly ticked shows as such; clicks go to select_all
    menu.addSeparator()
    labels = dict(_KIND_ITEMS)
    kind_boxes = {kind: add_box(labels[kind]) for kind in table.kinds()}
    menu.addSeparator()
    route_boxes = {key: add_box(label) for key, label in EOL_ROUTES}
    boxes = (*kind_boxes.values(), *route_boxes.values())
    btn = card.set_menu(menu)

    def apply():
        table.show_columns({k for k, b in kind_boxes.items() if b.isChecked()},
                           {k for k, b in route_boxes.items() if b.isChecked()})
        hidden = [b.text().lower() for b in boxes if not b.isChecked()]
        btn.setToolTip(f"Columns - hidden: {', '.join(hidden)}" if hidden else "Columns - all shown")
        all_box.setCheckState(Qt.Unchecked if len(hidden) == len(boxes)
                              else Qt.PartiallyChecked if hidden else Qt.Checked)

    def select_all():
        tick = not all(b.isChecked() for b in boxes)
        for b in boxes:
            b.blockSignals(True)
            b.setChecked(tick)
            b.blockSignals(False)
        apply()

    for box in boxes:
        box.toggled.connect(apply)
    all_box.clicked.connect(select_all)
    apply()


# ---------------------------------------------------------------------------
# EndOfLifeWidget - main tab
# ---------------------------------------------------------------------------


class EndOfLife(QWidget):
    def __init__(self, controller=None):
        super().__init__()
        self.controller = controller
        self.setObjectName("EndOfLifeWidget")

        self._frozen = False
        self._shown_data = None  # data the table was last built from; None = rebuild on next show
        if controller and hasattr(controller, "project_loaded"):
            controller.project_loaded.connect(self._on_project_reloaded)
        if controller and hasattr(controller, "chunk_updated"):
            _STRUCTURE_CHUNKS = {"str_foundation", "str_sub_structure", "str_super_structure", "str_misc"}
            controller.chunk_updated.connect(
                lambda name: self._on_structure_changed(name) if name in _STRUCTURE_CHUNKS else None
            )

        # page margins as on Carbon Emissions / Construction Works Data
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(24, 20, 24, 16)
        outer_layout.setSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # as on Transportation / Material: keep the scrollbar's room so width stays put
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)

        container = QWidget()
        main_layout = QVBoxLayout(container)
        main_layout.setSpacing(SP4)

        # Heading row and category totals card, as on Material / Transportation
        # (same helpers and #transportSummary style)
        head = QHBoxLayout()
        head.setContentsMargins(SP1, SP2, SP1, SP1)
        head.setSpacing(SP3)
        title = QLabel("End-of-life")
        title.setFont(font(FS_SECTION, FW_BOLD))
        self.count_lbl = _named_label("", "statLabel")
        self.count_lbl.setFont(font(FS_MD))
        self.total_lbl = QLabel("-")
        self.total_lbl.setFont(font(FS_SECTION, FW_BOLD))
        self.total_lbl.setToolTip("Total recovered value (reuse + scrap)")
        head.addWidget(title, 0, Qt.AlignBottom)
        head.addWidget(self.count_lbl, 0, Qt.AlignBottom)
        head.addStretch()
        head.addWidget(self.total_lbl, 0, Qt.AlignBottom)
        main_layout.addLayout(head)

        # two summary boxes, one below the other: recovered value (reuse + scrap)
        # per category, then each route's total. Both grids have one column per
        # category, so each route sits under a category column.
        cats, self._cat_lbls = _stat_grid([(label, "-") for _, label in CHUNKS])
        routes, self._route_lbls = _stat_grid([
            ("Reuse value", "-"), ("Scrap value", "-"), ("Dumping cost", "-"),
        ])
        # the empty last column: a blank widget, as Qt drops the spacing of an empty column
        routes.addWidget(QWidget(), 0, len(CHUNKS) - 1)
        routes.setColumnStretch(len(CHUNKS) - 1, 1)
        for grid in (cats, routes):
            summary = QFrame()
            summary.setObjectName("transportSummary")
            summary_layout = QVBoxLayout(summary)
            summary_layout.setContentsMargins(SP4, SP3, SP4, SP3)
            summary_layout.addLayout(grid)
            main_layout.addWidget(summary)

        # ── Included and Excluded tables, each in a card with a ⋮ column menu
        self.included_table = EndOfLifeTable(is_included=True, handler=self)
        self.excluded_table = EndOfLifeTable(is_included=False, handler=self)
        for table, title in ((self.included_table, "Included in End-of-life"),
                             (self.excluded_table, "Excluded from End-of-life")):
            card = TableCard(table, title)  # title and row count above the table
            card.count_rows()
            _column_menu(card, table)
            main_layout.addWidget(card)
        main_layout.addStretch()

        scroll.setWidget(container)
        outer_layout.addWidget(scroll)

    def _get_currency(self) -> str:
        try:
            data = self.controller.engine.fetch_chunk("general_info") or {}
            return data.get("project_currency", "")
        except Exception:
            return ""

    # ── Data Loading ─────────────────────────────────────────────────────

    def on_refresh(self):
        if not self.controller or not getattr(self.controller, "engine", None):
            return
        if LOG_DATA_UPDATES:  # DEBUG rebuild log
            _t0 = time.perf_counter()
            QTimer.singleShot(0, lambda: _dev_log(
                f"[End-of-life] rebuilt in {(time.perf_counter() - _t0) * 1000:.0f} ms"))

        result = self._compute()

        self._update_currency_headers(result["currency"])
        self._populate(self.included_table, result["included_items"])
        self._populate(self.excluded_table, result["excluded_items"])
        self._update_summary(result)
        self._shown_data = self._data_snapshot()

    def _update_currency_headers(self, currency: str):
        """Rates and amounts are in the project currency."""
        for t in (self.included_table, self.excluded_table):
            for col, (label, align, kind, _route, _id) in enumerate(t.columns):
                if kind in ("rate", "value"):
                    it = QTableWidgetItem(f"{label}\n({currency})" if currency else label)
                    it.setTextAlignment(align)
                    t.setHorizontalHeaderItem(col, it)

    def _populate(self, table: EndOfLifeTable, items):
        table.clear_rows()
        for category, chunk_id, comp_name, idx, item, routes, reason in items:
            if table.is_included:
                btns = ["edit", "exclude"]
            else:
                btns = ["edit"] if reason == REASON_INCOMPLETE else ["edit", "include"]
            table.add_row(category, item.get("values", {}), routes, reason, {
                "btns": btns, "chunk_id": chunk_id, "comp_name": comp_name,
                "idx": idx, "item": item,
            })
        table.update_height()

    def _update_summary(self, result: dict):
        def money(v):
            return f"{result['currency']} {fmt_comma(v)}".strip()

        self.total_lbl.setText(money(result["total_recovered_value"]))
        self.count_lbl.setText(f"{result['included_count']} of {result['total_count']} items included")
        for lbl, (_, cat) in zip(self._cat_lbls, CHUNKS):
            lbl.setText(money(result["cat_totals"][cat]))
        for lbl, (key, _) in zip(self._route_lbls, EOL_ROUTES):
            lbl.setText(money(result["route_totals"][key]))

    # ── Actions ──────────────────────────────────────────────────────────

    def _toggle_inclusion(
        self, chunk_id: str, comp_name: str, data_index: int, include: bool
    ):
        data = self.controller.engine.fetch_chunk(chunk_id) or {}
        if comp_name in data and data_index < len(data[comp_name]):
            target = data[comp_name][data_index]
            target["state"]["included_in_end_of_life"] = include
            self.controller.engine.stage_update(chunk_name=chunk_id, data=data)
            self._mark_dirty()
            # tells every page; this one rebuilds through _on_structure_changed
            self.controller.chunk_updated.emit(chunk_id)

    def _open_end_of_life_edit(
        self, chunk_id: str, comp_name: str, data_index: int, item: dict
    ):
        dialog = MaterialDialog(
            comp_name, parent=self, data=item, end_of_life_only=True
        )
        if dialog.exec():
            vals = dialog.get_values()
            v_vals = vals.get("values", {})
            data = self.controller.engine.fetch_chunk(chunk_id) or {}
            if comp_name in data and data_index < len(data[comp_name]):
                target = data[comp_name][data_index]
                target["values"]["end_of_life"] = v_vals.get("end_of_life")
                # the conversion factors are shared with carbon (one answer per
                # kind of unit); the dialog keeps carbon's answers in them
                target["values"]["cf"] = v_vals.get("cf")
                target["state"]["included_in_end_of_life"] = vals.get("state", {}).get(
                    "included_in_end_of_life", False
                )
                target["meta"]["modified_on"] = datetime.datetime.now().isoformat()
                self.controller.engine.stage_update(chunk_name=chunk_id, data=data)
                self._mark_dirty()
                # tells every page (Carbon shares cf); this one rebuilds through _on_structure_changed
                self.controller.chunk_updated.emit(chunk_id)

    def _mark_dirty(self):
        if self.controller and self.controller.engine:
            eng = self.controller.engine
            eng._last_keystroke_time = time.time()
            eng._has_unsaved_changes = True
            try:
                eng.on_dirty(True)
            except Exception:
                pass

    def _compute(self) -> dict:
        """Sort every material into Included (End-of-life ticked and
        complete) or Excluded (with its reason), and total the routes."""
        cat_totals = {label: 0.0 for _, label in CHUNKS}  # recovered value (reuse + scrap)
        route_totals = {key: 0.0 for key, _ in EOL_ROUTES}
        included_items = []
        excluded_items = []
        total_count = 0

        if not self.controller or not getattr(self.controller, "engine", None):
            return {
                "total_recovered_value": 0.0,
                "cat_totals": cat_totals,
                "route_totals": route_totals,
                "included_count": 0,
                "total_count": 0,
                "included_items": [],
                "excluded_items": [],
                "currency": "",
            }

        currency = self._get_currency()

        for chunk_id, category in CHUNKS:
            data = self.controller.engine.fetch_chunk(chunk_id) or {}
            for comp_name, items in data.items():
                for idx, item in enumerate(items):
                    state = item.get("state", {})
                    if state.get("in_trash", False):
                        continue

                    total_count += 1
                    v = item.get("values", {})
                    routes = eol_routes(v)
                    if not is_eol_complete(v):
                        reason = REASON_INCOMPLETE
                    elif state.get("included_in_end_of_life") is not True:
                        reason = REASON_EXCLUDED
                    else:
                        reason = ""
                    row = (category, chunk_id, comp_name, idx, item, routes, reason)
                    if reason:
                        excluded_items.append(row)
                    else:
                        for key, r in routes.items():
                            route_totals[key] += r["amount"]
                        cat_totals[category] += routes["reuse"]["amount"] + routes["scrap"]["amount"]
                        included_items.append(row)

        return {
            "total_recovered_value": route_totals["reuse"] + route_totals["scrap"],
            "cat_totals": cat_totals,
            "route_totals": route_totals,
            "included_count": len(included_items),
            "total_count": total_count,
            "included_items": included_items,
            "excluded_items": excluded_items,
            "currency": currency,
        }

    def freeze(self, frozen: bool = True):
        self._frozen = frozen
        self.included_table.action_delegate.set_frozen(frozen)
        self.excluded_table.action_delegate.set_frozen(frozen)

    def validate(self) -> dict:
        result = self._compute()
        warnings = []

        if result["total_count"] == 0:
            warnings.append(
                "No materials are available for end-of-life calculations - add material entries in the Construction Works Data section first"
            )
        elif result["included_count"] == 0:
            warnings.append(
                "No materials are included in end-of-life calculations - total recovered value is 0"
            )
        elif result["total_recovered_value"] == 0.0:
            warnings.append(
                f"Total recovered value is 0 - "
                f"{result['included_count']} of {result['total_count']} materials are included but none "
                f"yields a reuse or scrap value; check their End-of-life shares and rates"
            )

        missing = sum(
            1 for *_, reason in result["excluded_items"] if reason == REASON_INCOMPLETE
        )
        if missing:
            warnings.append(
                f"{missing} material item{'s' if missing != 1 else ''} excluded from end-of-life calculations - "
                f"End-of-life is not entered or is incomplete (shares, rates or conversion factors); "
                f"complete it with Edit on the End-of-life page"
            )

        return {"errors": [], "warnings": warnings}

    def get_data(self) -> dict:
        result = self._compute()
        return {
            "chunk": "end_of_life_data",
            "data": {
                "total_recovered_value": result["total_recovered_value"],
                # reuse and scrap as a value, dumping as a cost; sent to core per route
                "route_totals": result["route_totals"],
                "included_count": result["included_count"],
                "total_count": result["total_count"],
                "cat_totals": result["cat_totals"],
                "currency": result["currency"],
            },
        }

    def _data_snapshot(self) -> str:
        """Everything this page shows, as one string, to tell whether it changed while hidden."""
        if not self.controller or not getattr(self.controller, "engine", None):
            return ""
        return json.dumps([[self.controller.engine.fetch_chunk(c) for c, _ in CHUNKS], self._get_currency()], default=str)

    def _on_structure_changed(self, name):
        # Hidden: skip; showEvent rebuilds if the data differs from what the table was built from
        if self.isVisible():
            _dev_log(f"[End-of-life] {name} changed -> rebuild queued")  # DEBUG rebuild log
            QTimer.singleShot(0, self.on_refresh)

    def showEvent(self, event):
        super().showEvent(event)
        if self._shown_data is None or self._data_snapshot() != self._shown_data:
            _dev_log("[End-of-life] page shown -> data changed, rebuild")  # DEBUG rebuild log
            self.on_refresh()
        else:
            _dev_log("[End-of-life] page shown -> no change, kept")  # DEBUG rebuild log

    def _on_project_reloaded(self):
        _dev_log("[End-of-life] project loaded")  # DEBUG rebuild log
        self._shown_data = None
        if self.isVisible():
            self.on_refresh()