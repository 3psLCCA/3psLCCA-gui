from PySide6.QtGui import QColor
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QInputDialog,
    QMessageBox,
    QLabel,
    QMenu,
)
from PySide6.QtCore import Qt, QTimer, QEvent, QVariantAnimation, QEasingCurve
from three_ps_lcca_gui.gui.theme import (
    FS_MD, FS_SECTION, FS_SM, FW_BOLD, FW_SEMIBOLD,
    SP1, SP2, SP3, SP4, SP5, SP8,
)
from three_ps_lcca_gui.gui.themes import get_token, theme_manager
import time
import uuid
import datetime
import traceback

from .base_table import StructureTableWidget, _make_msgbox
from .material_dialog import MaterialDialog, name_key
from ...carbon_emission.widgets.material_emissions import REASON_EXCLUDED
from .defaults import PAGE_DEFAULT_SHEET, prune_deleted_components
from ...utils.definitions import UNIT_DISPLAY
from ...utils.validation_helpers import freeze_widgets
from ...utils.display_format import fmt, fmt_comma
from three_ps_lcca_gui.gui.styles import font
from ...utils.icons import make_icon
from ...utils.common_requested_data import get_chunk
from three_ps_lcca_gui.gui._CONFIG import LOG_DATA_UPDATES

# data update log: prints only with LOG_DATA_UPDATES on (_CONFIG.py)
_dev_log = print if LOG_DATA_UPDATES else (lambda *a, **k: None)


_FAB_FULL_TEXT = "+ Add Component"


def _muted() -> QColor:
    """Text blended 40 % toward the background - visibly grey in every theme."""
    t, b = QColor(get_token("text")), QColor(get_token("base"))
    return QColor(*(round(b + 0.6 * (a - b)) for a, b in (
        (t.red(), b.red()), (t.green(), b.green()), (t.blue(), b.blue()))))


_FAB_SIZE = 50  # px; keep in sync with border-radius (half) in main.qss

# ---------------------------------------------------------------------------
# StructureManagerWidget
# ---------------------------------------------------------------------------


class StructureManagerWidget(QWidget):
    total_changed = Signal()  # emitted whenever the computed total changes
    def __init__(self, controller, chunk_name):
        super().__init__()
        self.controller = controller
        self.chunk_name = chunk_name
        self.sections = {}
        self.data = {}
        self._page_registry: dict = {}

        self._frozen = False
        self._has_layout_tail = False  # trailing stretch + spacer present in container_layout
        self._add_material_btns = []
        self._del_comp_btns = []
        self._del_comp_btn_map: dict = {}
        self._section_search_cats: dict = {}

        self.main_layout = QVBoxLayout(self)

        # ── Page header: tab name, component count, tab total ────────────
        summary_bar = QWidget()
        summary_layout = QHBoxLayout(summary_bar)
        summary_layout.setContentsMargins(SP1, SP2, SP1, SP1)
        summary_layout.setSpacing(SP3)
        self.title_lbl = QLabel()
        self.title_lbl.setFont(font(FS_SECTION, FW_BOLD))
        self.count_lbl = QLabel()
        self.count_lbl.setFont(font(FS_MD))
        self.total_lbl = QLabel()
        self.total_lbl.setFont(font(FS_SECTION, FW_BOLD))
        self.total_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        summary_layout.addWidget(self.title_lbl, 0, Qt.AlignBottom)
        summary_layout.addWidget(self.count_lbl, 0, Qt.AlignBottom)
        summary_layout.addStretch()
        summary_layout.addWidget(self.total_lbl, 0, Qt.AlignBottom)
        self._summary_bar = summary_bar  # lives inside the scroll area (see refresh_ui)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        # keep the scrollbar's room so cards don't change width when it appears
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.scroll.setStyleSheet("QScrollArea { border: none; }")

        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setSpacing(SP4)
        self.scroll.setWidget(self.container)
        self.main_layout.addWidget(self.scroll)

        # Floating pill button (child of this widget, not in the layout)
        self.add_comp_btn = QPushButton("+", self)
        self.add_comp_btn.setToolTip("Add Component")
        self.add_comp_btn.installEventFilter(self)
        self.add_comp_btn.setObjectName("fabButton")
        self._fab_h = _FAB_SIZE
        self.add_comp_btn.setFixedHeight(self._fab_h)
        self.add_comp_btn.setCursor(Qt.PointingHandCursor)
        self.add_comp_btn.clicked.connect(self.add_new_component)
        self._fab_anim = QVariantAnimation(self)
        self._fab_anim.setDuration(180)
        self._fab_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fab_anim.valueChanged.connect(lambda w: self._place_fab(int(w)))
        self._fab_anim.finished.connect(self._on_fab_anim_done)
        self._set_fab_collapsed(True)
        self._place_fab(self._fab_h)
        theme_manager().theme_changed.connect(self._apply_theme)

    def _apply_theme(self):
        self.refresh_summary()

    def eventFilter(self, obj, event):
        # Collapsed "+" circle that expands to "+ Add Component" on hover
        if obj is self.add_comp_btn and event.type() in (QEvent.Enter, QEvent.Leave):
            self._animate_fab(event.type() == QEvent.Enter)
        return super().eventFilter(obj, event)

    def _set_fab_collapsed(self, collapsed: bool):
        """Collapsed: a large "+" (see main.qss). Expanded: normal-size label."""
        btn = self.add_comp_btn
        btn.setText("+" if collapsed else _FAB_FULL_TEXT)
        btn.setProperty("collapsed", collapsed)
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _fab_expanded_width(self) -> int:
        self._set_fab_collapsed(False)
        return self.add_comp_btn.sizeHint().width() + SP3

    def _place_fab(self, width: int):
        btn = self.add_comp_btn
        btn.setFixedWidth(width)
        btn.move(max(self.width() - width - SP8, 0), max(self.height() - self._fab_h - SP5, 0))
        btn.raise_()

    def _animate_fab(self, expand: bool):
        btn = self.add_comp_btn
        self._fab_anim.stop()
        self._fab_anim.setStartValue(btn.width())
        if expand:
            self._fab_anim.setEndValue(self._fab_expanded_width())
        else:
            self._fab_anim.setEndValue(self._fab_h)
        self._fab_anim.start()

    def _on_fab_anim_done(self):
        if self.add_comp_btn.width() <= self._fab_h:
            self._set_fab_collapsed(True)

    def _reposition_fab(self):
        self._place_fab(self.add_comp_btn.width() or self._fab_h)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition_fab()

    def showEvent(self, event):
        super().showEvent(event)
        self._reposition_fab()

    def _get_registry(self) -> dict:
        return self.controller.engine.fetch_chunk("str_component_registry") or {}

    def _save_registry(self, registry: dict):
        self.controller.engine.stage_update(
            chunk_name="str_component_registry", data=registry
        )

    def _ensure_page_registry(self, registry: dict) -> dict:
        """Return page registry, seeding from STRUCTURE_DEFAULTS if absent (migration)."""
        if self.chunk_name in registry:
            return registry[self.chunk_name]

        from .defaults import STRUCTURE_DEFAULTS, PAGE_DEFAULT_SHEET
        import copy
        page_defaults = STRUCTURE_DEFAULTS.get(self.chunk_name, {})
        default_sheet = PAGE_DEFAULT_SHEET.get(self.chunk_name, "Miscellaneous")
        data = self.controller.engine.fetch_chunk(self.chunk_name) or {}

        page_reg: dict = {}
        # Absorb existing chunk components first (preserves user data)
        for comp in data:
            if isinstance(data[comp], list):
                sc = page_defaults.get(comp, {}).get(
                    "search_cat", {"component": comp, "sheet": default_sheet}
                )
                page_reg[comp] = {"search_cat": sc, "is_deleted": False}
        # Add any defaults not already in chunk
        for comp, meta in page_defaults.items():
            if comp not in page_reg:
                page_reg[comp] = copy.deepcopy(meta)

        registry[self.chunk_name] = page_reg
        self._save_registry(registry)
        return page_reg

    def on_refresh(self):
        try:
            if not self.controller or not getattr(self.controller, "engine", None):
                return

            registry = self._get_registry()
            self._page_registry = self._ensure_page_registry(registry)
            data = self.controller.engine.fetch_chunk(self.chunk_name) or {}

            # Auto-heal: if a component has active materials but is still marked
            # is_deleted (e.g. restored from trash outside the normal path), clear it.
            healed = False
            for comp_name, meta in self._page_registry.items():
                if meta.get("is_deleted", False):
                    active = [
                        i for i in data.get(comp_name, [])
                        if not i.get("state", {}).get("in_trash", False)
                    ]
                    if active:
                        meta["is_deleted"] = False
                        healed = True
            # Drop deleted components left with nothing to restore (older projects)
            data_pruned, reg_pruned = prune_deleted_components(self.chunk_name, data, registry)
            if data_pruned:
                self.controller.engine.stage_update(chunk_name=self.chunk_name, data=data)
            if healed or reg_pruned:
                self._save_registry(registry)

            info = self.controller.engine.fetch_chunk("general_info") or {}
            self._currency = str(info.get("project_currency", ""))
            self.data = data
            self.refresh_ui()
        except Exception as e:
            print(f"[ERROR] on_refresh crashed: {e}")
            traceback.print_exc()

    def refresh_ui(self):
        while self.container_layout.count():
            item = self.container_layout.takeAt(0)
            widget = item.widget()
            if widget and widget is not self._summary_bar:
                widget.setParent(None)

        self._has_layout_tail = False
        # Summary bar scrolls with the content instead of taking fixed space
        self.container_layout.addWidget(self._summary_bar)
        self._summary_bar.show()

        self.sections = {}
        self._add_material_btns = []
        self._del_comp_btns = []
        self._del_comp_btn_map = {}
        self._section_search_cats = {}
        currency = getattr(self, "_currency", "")

        for comp_name, meta in self._page_registry.items():
            if meta.get("is_deleted", False):
                continue  # explicitly deleted by user via "Delete Component"
            items = self.data.get(comp_name, [])
            active = [i for i in items if not i.get("state", {}).get("in_trash", False)]
            search_cat = meta.get("search_cat")
            self.create_section(comp_name, has_items=bool(active), search_cat=search_cat)
            table = self.sections.get(comp_name)
            if table:
                table.set_currency(currency)
                for original_index, item in enumerate(items):
                    if not item.get("state", {}).get("in_trash", False):
                        table.add_row(item, original_index)

        self.container_layout.addStretch()
        # Room below the last component so the floating button never covers it
        self.container_layout.addSpacing(self._fab_h + SP5)
        self._has_layout_tail = True
        self.container.adjustSize()
        self._update_summary()

        if getattr(self, "_frozen", False):
            self.freeze(True)

    def _update_summary(self):
        total = 0.0
        count = 0
        components = 0
        for items in self.data.values():
            comp_has_items = False
            for item in items:
                if not item.get("state", {}).get("in_trash", False):
                    v = item.get("values", {})
                    try:
                        total += float(v.get("quantity") or 0) * float(v.get("rate") or 0)
                    except (TypeError, ValueError):
                        pass  # non-numeric quantity/rate: item adds nothing to the total
                    count += 1
                    comp_has_items = True
            if comp_has_items:
                components += 1
        self._computed_total      = total
        self._computed_count      = count
        self._computed_components = components
        self.refresh_summary()
        self.total_changed.emit()

    def focus_item(self, comp_name: str, data_index: int):
        """Scroll to the item's row and select it (used by the Summary tab).
        Deferred one tick so a tab that was just switched to has its layout."""
        def _do():
            table = self.sections.get(comp_name)
            if table is None:
                return
            for r in range(table.rowCount()):
                cell = table.item(r, 6)
                if cell and cell.data(Qt.UserRole) == data_index:
                    table.selectRow(r)
                    self.scroll.ensureWidgetVisible(table)
                    return
        QTimer.singleShot(0, _do)

    def set_section_name(self, name: str):
        self._section_name = name
        self.refresh_summary()

    def refresh_summary(self):
        """Page header: tab name, count of components with materials, tab subtotal."""
        muted = _muted().name()
        cur = getattr(self, "_currency", "")
        cur_html = (f"<span style='font-size: {FS_SM}pt; font-weight: {FW_SEMIBOLD};"
                    f" color: {muted};'> {cur}</span>" if cur else "")
        self.title_lbl.setText(getattr(self, "_section_name", "") or "Section")
        n = getattr(self, "_computed_components", 0)
        self.count_lbl.setText(f"{n} component" + ("" if n == 1 else "s"))
        self.count_lbl.setStyleSheet(f"color: {muted}; padding-bottom: 2px;")
        self.total_lbl.setText(fmt_comma(getattr(self, "_computed_total", 0.0)) + cur_html)

    def create_section(self, name, has_items=False, search_cat=None):
        self._section_search_cats[name] = search_cat

        # Card: heading row (title, count, total, "more" menu), the table
        # and an "Add material" footer, inside one rounded border.
        table = StructureTableWidget(self, name, framed=False)
        self.sections[name] = table
        group = table.card()

        menu = QMenu(group)
        menu.setObjectName("cardMenu")  # look: QMenu#cardMenu in main.qss
        rename_act = menu.addAction("Rename component")
        rename_act.triggered.connect(lambda checked=False, n=name: self.rename_component(n))
        menu.addSeparator()
        del_act = menu.addAction("Clear all items" if has_items else "Delete component")
        del_act.triggered.connect(lambda checked=False, n=name: self.delete_component(n))
        # rows and theme change without a rebuild - set label and icons when it opens
        def _on_menu_show(t=table, r=rename_act, d=del_act):
            r.setIcon(make_icon("edit"))
            d.setIcon(make_icon("trash", color=get_token("danger")))
            d.setText("Clear all items" if t.rowCount() else "Delete component")
        menu.aboutToShow.connect(_on_menu_show)
        more_btn = group.set_menu(menu)
        freeze_widgets(self._frozen, more_btn)
        self._del_comp_btns.append(more_btn)
        self._del_comp_btn_map[name] = del_act

        footer = group.add_footer()
        footer.clicked.connect(lambda checked=False, n=name: self.open_dialog(n))
        freeze_widgets(self._frozen, footer)
        self._add_material_btns.append(footer)

        def _sync_footer(*_, t=table, f=footer):
            empty = t.rowCount() == 0
            f.setText("+  Add first material" if empty else "+  Add material")
            t.setVisible(not empty)  # no rows: just the heading and the Add row

        table.model().rowsInserted.connect(_sync_footer)
        table.model().rowsRemoved.connect(_sync_footer)
        _sync_footer()

        # Sections added after refresh_ui (Add Component) must go above the
        # trailing stretch + spacer, otherwise they leave a blank gap above them.
        tail = 2 if self._has_layout_tail else 0
        self.container_layout.insertWidget(self.container_layout.count() - tail, group)

    def add_material(self, comp_name, mat_dict, is_trash=False):
        now = datetime.datetime.now().isoformat()

        values = dict(mat_dict.get("values", {}))
        meta_in = mat_dict.get("meta", {})
        state_in = mat_dict.get("state", {})

        db_original = dict(meta_in.get("db_original") or {})

        new_entry = {
            "id": str(uuid.uuid4()),
            "values": values,
            "meta": {
                "created_on": now,
                "modified_on": now,
                "source": meta_in.get("source", "manual"),
                "source_db_key": meta_in.get("source_db_key", ""),
                "db_original": db_original,
            },
            "state": {
                "in_trash": is_trash,
                "included_in_carbon_emission": state_in.get("included_in_carbon_emission", True),
                "included_in_end_of_life": state_in.get("included_in_end_of_life", False),
                "allow_edit_checked": state_in.get("allow_edit_checked", False),
            },
        }

        current_data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
        if comp_name not in current_data:
            current_data[comp_name] = []

        current_data[comp_name].append(new_entry)
        self.controller.engine.stage_update(
            chunk_name=self.chunk_name, data=current_data
        )
        _dev_log(f"[Construction Works] {self.chunk_name} > {comp_name}: added "
                 f"{new_entry.get('values', {}).get('material_name', '')!r}")  # DEBUG data update log
        self.controller.chunk_updated.emit(self.chunk_name)
        self.save_current_state()

        if is_trash:
            self.on_refresh()
            return

        original_index = len(current_data[comp_name]) - 1
        self.data = current_data
        # Also ensure the component exists in page registry. Read it fresh:
        # the Trash tab may have removed a deleted component since our copy.
        registry = self._get_registry()
        if comp_name not in registry.get(self.chunk_name, {}):
            default_sheet = PAGE_DEFAULT_SHEET.get(self.chunk_name, "Miscellaneous")
            registry.setdefault(self.chunk_name, {})[comp_name] = {
                "search_cat": {"component": comp_name, "sheet": default_sheet},
                "is_deleted": False,
            }
            self._page_registry = registry[self.chunk_name]
            self._save_registry(registry)
        table = getattr(self, "sections", {}).get(comp_name)
        if table:
            table.insert_row_at_position(new_entry, original_index)
            self._update_summary()
        else:
            self.on_refresh()

    def _get_project_country(self) -> str:
        try:
            return (
                self.controller.get_chunk("general_info").get("project_country", "")
                or ""
            )
        except Exception:
            return ""

    def _get_project_sor_db(self) -> str:
        try:
            return (
                self.controller.get_chunk("general_info").get("sor_database", "") or ""
            )
        except Exception:
            return ""

    def _existing_names(self, comp_name) -> set:
        """Return lowercased active material names for comp_name."""
        data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
        return {
            name_key(item.get("values", {}).get("material_name"))
            for item in data.get(comp_name, [])
            if not item.get("state", {}).get("in_trash", False)
        }

    def open_dialog(self, comp_name):
        dialog = MaterialDialog(
            comp_name,
            self,
            country=self._get_project_country(),
            sor_db_key=self._get_project_sor_db(),
            search_cat=self._section_search_cats.get(comp_name),
        )

        def _on_material_added(values):
            name = values.get("values", {}).get("material_name", "").strip()
            existing = self._existing_names(comp_name)
            # print(f"[DUP CHECK] name='{name}'  name_lower='{name.lower()}'")
            # print(f"[DUP CHECK] existing names: {existing}")
            # print(f"[DUP CHECK] match={name.lower() in existing}")
            if name_key(name) in existing:
                QMessageBox.warning(
                    self,
                    "Duplicate Name",
                    f'A material named "{name}" already exists in "{comp_name}".\n'
                    "Use a different name.",
                )
                return
            self.add_material(comp_name, values)
            dialog._reset_for_next(name)

        dialog.material_added.connect(_on_material_added)
        dialog.exec()

    def open_edit_dialog(self, comp_name, original_index):
        try:
            # Always fetch fresh so the dialog reflects changes made by other pages
            # (e.g. end-of-life toggling included_in_end_of_life) since last load.
            current_data = get_chunk(self.chunk_name)
            self.data = current_data
            items = current_data.get(comp_name, [])

            if original_index < len(items):
                item_to_edit = items[original_index]

                dialog = MaterialDialog(
                    comp_name,
                    self,
                    data=item_to_edit,
                    country=self._get_project_country(),
                    sor_db_key=self._get_project_sor_db(),
                )
                if dialog.exec():
                    new_data = dialog.get_values()
                    new_values = dict(new_data.get("values", {}))
                    new_meta = new_data.get("meta", {})
                    new_state = new_data.get("state", {})

                    new_db_original = new_meta.get("db_original")
                    # read before the values are replaced: get_values() has no exclusion_reason
                    old_reasons = item_to_edit["values"].get("exclusion_reason") or {}
                    item_to_edit["values"] = new_values
                    now = datetime.datetime.now().isoformat()
                    item_to_edit["meta"]["modified_on"] = now
                    item_to_edit["meta"]["source"] = new_meta.get("source", item_to_edit["meta"].get("source", "manual"))
                    if new_db_original is not None:
                        item_to_edit["meta"]["db_original"] = new_db_original
                    new_carbon_flag = new_state.get("included_in_carbon_emission", True)
                    # excluded by the user on the Emissions page: stays excluded while it
                    # keeps its carbon data (an Incomplete or Suspicious one is re-checked)
                    if new_carbon_flag and old_reasons.get("carbon") == REASON_EXCLUDED:
                        new_carbon_flag = False
                        new_values["exclusion_reason"] = dict(old_reasons)
                    item_to_edit["state"]["included_in_carbon_emission"] = new_carbon_flag
                    item_to_edit["state"]["included_in_end_of_life"] = new_state.get("included_in_end_of_life", False)
                    item_to_edit["state"]["allow_edit_checked"] = new_state.get("allow_edit_checked", False)

                    self.controller.engine.stage_update(
                        chunk_name=self.chunk_name, data=current_data
                    )
                    _dev_log(f"[Construction Works] {self.chunk_name} > {comp_name}: updated "
                             f"{item_to_edit.get('values', {}).get('material_name', '')!r}")  # DEBUG data update log
                    self.controller.chunk_updated.emit(self.chunk_name)
                    self.save_current_state()

                    def _do_edit():
                        self.data = current_data
                        table = getattr(self, "sections", {}).get(comp_name)
                        if table:
                            # Find the visual row whose col-6 UserRole matches original_index
                            visual_row = None
                            for r in range(table.rowCount()):
                                cell = table.item(r, 6)
                                if cell and cell.data(Qt.UserRole) == original_index:
                                    visual_row = r
                                    break

                            if visual_row is not None:
                                v = new_values
                                # Surgical update of cells 0-5
                                cells_updated = 0
                                for col, text in [
                                    (0, v.get("material_name", "New Item")),
                                    (1, fmt(v.get("quantity"))),
                                    (2, UNIT_DISPLAY.get(v.get("unit", "").lower(), v.get("unit", ""))),
                                    (3, fmt_comma(v.get("rate"))),
                                    (4, v.get("rate_source", "Manual")),
                                ]:
                                    it = table.item(visual_row, col)
                                    if it:
                                        it.setText(text)
                                        cells_updated += 1

                                try:
                                    rate = float(v.get("rate") or 0)
                                    qty = float(v.get("quantity") or 0)
                                    total = rate * qty
                                except (ValueError, TypeError):
                                    total = 0.0

                                it_total = table.item(visual_row, 5)
                                if it_total:
                                    it_total.setText(fmt_comma(total))
                                    cells_updated += 1

                                # If cells are missing (None), fallback to full refresh
                                if cells_updated < 6:
                                    self.on_refresh()
                                else:
                                    table.update_height()
                                    self._update_summary()
                            else:
                                self.on_refresh()
                        else:
                            self.on_refresh()

                    QTimer.singleShot(0, _do_edit)
        except Exception as e:

            print(f"[ERROR] open_edit_dialog crashed: {e}")
            traceback.print_exc()

    def toggle_trash_status(self, comp_name, data_index, should_trash):
        data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
        if comp_name not in data or len(data[comp_name]) <= data_index:
            return

        item = data[comp_name][data_index]
        mat_uuid = item.get("id")
        mat_name = item.get("values", {}).get("material_name", "")

        # If trashing, warn about all pages that reference this material
        if should_trash and mat_uuid:
            state = item.get("state", {})
            impacts = []

            if state.get("included_in_carbon_emission") is True:
                impacts.append("• Carbon Emissions — this material contributes to carbon calculations")

            if state.get("included_in_end_of_life") is True:
                impacts.append("• End-of-life — this material is included in end-of-life calculations")

            transport = self.controller.engine.fetch_chunk("transport_data") or {}
            affected_deliveries = [
                v.get("vehicle", {}).get("name", "Unnamed")
                for v in transport.get("vehicles", [])
                if not v.get("state", {}).get("in_trash", False)
                and any(
                    (m.get("uuid") if isinstance(m, dict) else m) == mat_uuid
                    for m in v.get("materials", [])
                )
            ]
            if affected_deliveries:
                impacts.append(
                    "• Transport Deliveries — referenced in: "
                    + ", ".join(affected_deliveries)
                )

            if impacts:
                reply = QMessageBox.warning(
                    self,
                    "Material Referenced in Other Pages",
                    f'"{mat_name}" is used in:\n\n'
                    + "\n".join(impacts)
                    + "\n\nMoving to trash will exclude it from all these calculations.\n\nContinue?",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if reply == QMessageBox.No:
                    return
                # Remove from deliveries and snapshot the removed entries for restore
                removed_from = []
                for v in transport.get("vehicles", []):
                    before = v.get("materials", [])
                    removed = [m for m in before if (m.get("uuid") if isinstance(m, dict) else m) == mat_uuid]
                    if removed:
                        v["materials"] = [m for m in before if m not in removed]
                        removed_from.append({"vehicle_id": v.get("id"), "entry": removed[0]})
                if removed_from:
                    self.controller.engine.stage_update(chunk_name="transport_data", data=transport)
                # Store snapshot so restore can put it back
                item.setdefault("state", {})["_transport_snapshot"] = removed_from

        if "state" not in item:
            item["state"] = {}
        item["state"]["in_trash"] = should_trash
        self.data = data

        self.controller.engine.stage_update(chunk_name=self.chunk_name, data=data)
        _dev_log(f"[Construction Works] {self.chunk_name} > {comp_name}: "
                 f"{'trashed' if should_trash else 'restored'} item #{data_index}")  # DEBUG data update log
        # If restoring a material whose component was deleted, un-delete the component
        if not should_trash:
            registry = self._get_registry()
            comp_meta = registry.get(self.chunk_name, {}).get(comp_name, {})
            if comp_meta.get("is_deleted", False):
                comp_meta["is_deleted"] = False
                self._page_registry = registry[self.chunk_name]
                self._save_registry(registry)
        self.controller.chunk_updated.emit(self.chunk_name)
        self.save_current_state()

        if should_trash and mat_uuid:
            self.controller.material_trashed.emit(mat_uuid)

        def _do_refresh():
            table = self.sections.get(comp_name)
            if should_trash:
                if table:
                    table.remove_row_by_index(data_index)
                self._update_summary()
            else:
                if table:
                    # Section already visible — insert the restored row
                    currency = getattr(self, "_currency", "")
                    table.set_currency(currency)
                    table.add_row(item, data_index)
                    table.update_height()
                    self._update_summary()
                else:
                    # Section was hidden (all items were trashed) — rebuild
                    self.on_refresh()
                    return
            main_view = self.window().findChild(QWidget, "StructureTabView")
            if main_view:
                main_view.update_trash_count()

        QTimer.singleShot(0, _do_refresh)

    def add_new_component(self):
        dialog = QInputDialog(self)
        dialog.setWindowTitle("New Component")
        dialog.setLabelText("Enter Component Name:")
        dialog.setOkButtonText("Add")
        ok = dialog.exec()
        name = dialog.textValue()
        if ok and name.strip():
            clean_name = name.strip()
            active_comps = {
                k.lower() for k, v in self._page_registry.items()
                if not v.get("is_deleted", False)
            }
            if clean_name.lower() in active_comps:
                QMessageBox.warning(
                    self, "Duplicate Component",
                    f'A component named "{clean_name}" already exists.',
                )
                return
            default_sheet = PAGE_DEFAULT_SHEET.get(self.chunk_name, "Miscellaneous")
            # Update registry: a deleted component of this name comes back
            registry = self._get_registry()
            page_reg = registry.setdefault(self.chunk_name, {})
            revived = clean_name in page_reg
            meta = page_reg.get(clean_name, {})
            meta.setdefault("search_cat", {"component": clean_name, "sheet": default_sheet})
            meta["is_deleted"] = False
            page_reg[clean_name] = meta
            self._page_registry = page_reg
            self._save_registry(registry)
            # Update chunk: keep its items still in the trash
            current_data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
            current_data.setdefault(clean_name, [])
            self.controller.engine.stage_update(chunk_name=self.chunk_name, data=current_data)
            _dev_log(f"[Construction Works] {self.chunk_name}: added component {clean_name!r} (no chunk_updated)")  # DEBUG data update log
            self.save_current_state()
            if revived:
                self.on_refresh()  # back in its old position, not at the bottom
                return
            self.create_section(clean_name, has_items=False, search_cat=meta["search_cat"])
            self.refresh_summary()  # component count

    def rename_component(self, old_name):
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Rename Component")
        dialog.setLabelText("New name:")
        dialog.setTextValue(old_name)
        dialog.setOkButtonText("Rename")
        if not dialog.exec():
            return
        new_name = dialog.textValue().strip()
        if not new_name or new_name == old_name:
            return
        active_comps = {
            k.lower() for k, v in self._page_registry.items()
            if k != old_name and not v.get("is_deleted", False)
        }
        if new_name.lower() in active_comps:
            QMessageBox.warning(
                self, "Duplicate Component",
                f'A component named "{new_name}" already exists.',
            )
            return
        # Update chunk: rename key, preserve items. A deleted component of the
        # new name may still have items in the trash: keep them, after ours.
        current_data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
        moved = current_data.pop(old_name, [])
        current_data[new_name] = moved + current_data.get(new_name, [])
        self.controller.engine.stage_update(chunk_name=self.chunk_name, data=current_data)
        _dev_log(f"[Construction Works] {self.chunk_name}: renamed component {old_name!r} -> {new_name!r}")  # DEBUG data update log
        # Update registry: rename key, update search_cat component name
        registry = self._get_registry()
        page_reg = registry.setdefault(self.chunk_name, {})
        meta = page_reg.pop(old_name, {"search_cat": {}, "is_deleted": False})
        if isinstance(meta.get("search_cat"), dict):
            meta["search_cat"]["component"] = new_name
        page_reg[new_name] = meta
        self._page_registry = page_reg
        self._save_registry(registry)
        self.controller.chunk_updated.emit(self.chunk_name)
        self.save_current_state()
        self.on_refresh()

    def delete_component(self, name):
        current_data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
        items = current_data.get(name, [])
        active_count = sum(
            1 for i in items if not i.get("state", {}).get("in_trash", False)
        )

        if active_count:
            # "Clear All" — move materials to trash, component stays (is_deleted=False)
            msg = f'Move all {active_count} item(s) in "{name}" to trash?'
            box = _make_msgbox(self, QMessageBox.Warning, "Clear All", msg)
            if box.exec() != QMessageBox.Yes:
                return
            for item in items:
                item.setdefault("state", {})["in_trash"] = True
            self.controller.engine.stage_update(chunk_name=self.chunk_name, data=current_data)
            _dev_log(f"[Construction Works] {self.chunk_name} > {name}: moved {active_count} item(s) to trash")  # DEBUG data update log
            # is_deleted stays False — section remains visible with empty table
            self.controller.chunk_updated.emit(self.chunk_name)
            self.save_current_state()
            self.data = current_data
            self.refresh_ui()
            main_view = self.window().findChild(QWidget, "StructureTabView")
            if main_view:
                main_view.update_trash_count()
        else:
            # "Delete Component" — no active items, mark deleted and hide section
            msg = f'Delete component "{name}"?\n\nIt will be hidden but can be recovered by restoring its materials from the trash.'
            box = _make_msgbox(self, QMessageBox.Warning, "Delete Component", msg)
            if box.exec() != QMessageBox.Yes:
                return
            registry = self._get_registry()
            registry.setdefault(self.chunk_name, {}).setdefault(name, {})["is_deleted"] = True
            # nothing in the trash to restore it from: drop its empty key too
            data_pruned, _ = prune_deleted_components(self.chunk_name, current_data, registry)
            if data_pruned:
                self.controller.engine.stage_update(chunk_name=self.chunk_name, data=current_data)
            self._page_registry = registry[self.chunk_name]
            self._save_registry(registry)
            _dev_log(f"[Construction Works] {self.chunk_name}: deleted component {name!r}")  # DEBUG data update log
            self.controller.chunk_updated.emit(self.chunk_name)
            self.save_current_state()
            self.data = current_data
            self.refresh_ui()

    def freeze(self, frozen: bool = True):
        self._frozen = frozen
        freeze_widgets(frozen, self.add_comp_btn, *self._add_material_btns, *self._del_comp_btns)
        for table in self.sections.values():
            table.freeze(frozen)

    def save_current_state(self):
        if self.controller and self.controller.engine:
            eng = self.controller.engine
            eng._last_keystroke_time = time.time()
            eng._has_unsaved_changes = True
            try:
                eng.on_dirty(True)
            except Exception:
                pass


