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
    QFrame,
    QMenu,
)
from PySide6.QtCore import Qt, QTimer, QEvent, QVariantAnimation, QEasingCurve
from three_ps_lcca_gui.gui.theme import (
    BTN_SM, FS_MD, FS_SECTION, FS_SM, FW_BOLD, FW_SEMIBOLD, RADIUS_LG,
    SP1, SP2, SP3, SP4, SP5, SP8,
)
from three_ps_lcca_gui.gui.themes import get_token, theme_manager
import time
import uuid
import datetime
import traceback

from .base_table import StructureTableWidget, _make_msgbox, _muted
from .defaults import COMPONENT_DISPLAY_TITLES
from .material_dialog import MaterialDialog
from ...utils.definitions import UNIT_DISPLAY
from ...utils.validation_helpers import freeze_widgets
from ...utils.display_format import fmt, fmt_comma
from three_ps_lcca_gui.gui.styles import font
from ...utils.icons import make_icon
from ...utils.common_requested_data import get_chunk


_FAB_FULL_TEXT = "+ Add Component"


class _AddRow(QPushButton):
    """Card footer: the whole row is the "+ Add material" button, its
    text centred. Hovering anywhere on the row shades the link."""

    HEIGHT = BTN_SM + 2 * SP2  # set in the stylesheet - QSS overrides setFixedHeight

    def __init__(self):
        super().__init__()
        self.setObjectName("cardFooter")
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP3, 0, SP3, 0)
        self.link = QLabel()
        self.link.setFont(font(FS_MD, FW_SEMIBOLD))
        self.link.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(self.link, 0, Qt.AlignCenter)
        self._colors = ("", "")

    def set_colors(self, normal, hover):
        self._colors = (normal, hover)
        self._shade(self.underMouse())

    def _shade(self, hot):
        self.link.setStyleSheet(f"color: {self._colors[hot]}; background: transparent;")
        if self.property("hot") != hot:  # row background shade, see _style_card
            self.setProperty("hot", hot)
            self.style().unpolish(self)
            self.style().polish(self)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._shade(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._shade(False)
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
        self._cards = []  # (card, footer row) - restyled on theme change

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
        for card, footer in self._cards:
            self._style_card(card, footer)
        self.refresh_summary()

    @staticmethod
    def _style_card(card, footer):
        card.setStyleSheet(
            f"QFrame#compCard {{ background-color: {get_token('base')};"
            f" border: 1px solid {get_token('surface_mid')}; border-radius: {RADIUS_LG}px; }}"
        )
        primary = QColor(get_token("primary"))
        r, g, b = primary.red(), primary.green(), primary.blue()
        footer.setStyleSheet(
            f"QPushButton#cardFooter {{ background: transparent; border: none; padding: 0px;"
            f" border-bottom-left-radius: {RADIUS_LG - 1}px; border-bottom-right-radius: {RADIUS_LG - 1}px;"
            f" min-height: {_AddRow.HEIGHT}px; max-height: {_AddRow.HEIGHT}px; }}"
            f"QPushButton#cardFooter[hot=\"true\"] {{ background: rgba({r}, {g}, {b}, 28); }}"
            f"QPushButton#cardFooter:pressed {{ background: rgba({r}, {g}, {b}, 40); }}"
        )
        dark = QColor(get_token("base")).lightness() < 128
        hover = (primary.lighter(130) if dark else primary.darker(130)).name()
        footer.set_colors(primary.name(), hover)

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
            if healed:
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
        self._cards = []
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

        # Card: the table (heading row with a "more" menu, column titles,
        # rows) and an "Add material" footer, inside one rounded border.
        group = QFrame()
        group.setObjectName("compCard")
        g_layout = QVBoxLayout(group)
        g_layout.setContentsMargins(1, 1, 1, 1)  # inside the 1 px border
        g_layout.setSpacing(0)

        table = StructureTableWidget(self, name, framed=False)
        table.title = COMPONENT_DISPLAY_TITLES.get((self.chunk_name, " ".join(name.split())), name)
        self.sections[name] = table

        menu = QMenu(group)
        # even spacing: icon, gap, text and separator share the SP2/SP3 grid
        menu.setStyleSheet(
            f"QMenu {{ padding: {SP1}px; }}"
            f"QMenu::item {{ padding: {SP2}px {SP4}px {SP2}px {SP2}px; }}"
            f"QMenu::icon {{ padding-left: {SP3}px; }}"
            f"QMenu::separator {{ margin: {SP1}px {SP2}px; }}"
        )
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
        more_btn = table.set_menu(menu)
        freeze_widgets(self._frozen, more_btn)
        self._del_comp_btns.append(more_btn)
        self._del_comp_btn_map[name] = del_act

        footer = _AddRow()
        footer.clicked.connect(lambda checked=False, n=name: self.open_dialog(n))
        freeze_widgets(self._frozen, footer)
        self._add_material_btns.append(footer)

        def _sync_footer(*_, t=table, f=footer):
            empty = t.rowCount() == 0
            f.link.setText("+  Add first material" if empty else "+  Add material")

        table.model().rowsInserted.connect(_sync_footer)
        table.model().rowsRemoved.connect(_sync_footer)
        _sync_footer()
        self._style_card(group, footer)
        self._cards.append((group, footer))

        g_layout.addWidget(table)
        g_layout.addWidget(footer)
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
                "included_in_recyclability": state_in.get("included_in_recyclability", False),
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
        self.controller.chunk_updated.emit(self.chunk_name)
        self.save_current_state()

        if is_trash:
            self.on_refresh()
            return

        original_index = len(current_data[comp_name]) - 1
        self.data = current_data
        # Also ensure the component exists in page registry
        if comp_name not in self._page_registry:
            registry = self._get_registry()
            from .defaults import PAGE_DEFAULT_SHEET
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
            item.get("values", {}).get("material_name", "").strip().lower()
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
            if name.lower() in existing:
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
            # (e.g. recycling toggling included_in_recyclability) since last load.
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
                    item_to_edit["values"] = new_values
                    now = datetime.datetime.now().isoformat()
                    item_to_edit["meta"]["modified_on"] = now
                    item_to_edit["meta"]["source"] = new_meta.get("source", item_to_edit["meta"].get("source", "manual"))
                    if new_db_original is not None:
                        item_to_edit["meta"]["db_original"] = new_db_original
                    item_to_edit["state"]["included_in_carbon_emission"] = new_state.get("included_in_carbon_emission", True)
                    item_to_edit["state"]["included_in_recyclability"] = new_state.get("included_in_recyclability", False)
                    item_to_edit["state"]["allow_edit_checked"] = new_state.get("allow_edit_checked", False)

                    self.controller.engine.stage_update(
                        chunk_name=self.chunk_name, data=current_data
                    )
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

            if state.get("included_in_recyclability") is True:
                impacts.append("• Recycling — this material is included in recyclability calculations")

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
            from .defaults import PAGE_DEFAULT_SHEET
            default_sheet = PAGE_DEFAULT_SHEET.get(self.chunk_name, "Miscellaneous")
            # Update registry
            registry = self._get_registry()
            registry.setdefault(self.chunk_name, {})[clean_name] = {
                "search_cat": {"component": clean_name, "sheet": default_sheet},
                "is_deleted": False,
            }
            self._page_registry = registry[self.chunk_name]
            self._save_registry(registry)
            # Update chunk
            current_data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
            current_data[clean_name] = []
            self.controller.engine.stage_update(chunk_name=self.chunk_name, data=current_data)
            sc = registry[self.chunk_name][clean_name]["search_cat"]
            self.create_section(clean_name, has_items=False, search_cat=sc)
            self.refresh_summary()  # component count
            self.save_current_state()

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
        # Update chunk: rename key, preserve items
        current_data = self.controller.engine.fetch_chunk(self.chunk_name) or {}
        current_data[new_name] = current_data.pop(old_name, [])
        self.controller.engine.stage_update(chunk_name=self.chunk_name, data=current_data)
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
            self._page_registry = registry[self.chunk_name]
            self._save_registry(registry)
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


