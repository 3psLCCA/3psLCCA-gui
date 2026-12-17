from PySide6.QtWidgets import (
    QTabWidget,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QFrame,
    QStackedWidget,
    QFileDialog,
    QMessageBox,
    QMenu,
    QApplication,
)
import os

from PySide6.QtCore import QThread, Signal, QSize, Qt, QStandardPaths, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from ..utils.icons import make_icon
from ..utils.busy_status import busy_status
from three_ps_lcca_gui.gui.themes import get_token, theme_manager
from three_ps_lcca_gui.gui.theme import FS_SM
from ..utils.form_builder.form_builder import make_section_label
from ..utils.validation_helpers import LOCK_TOOLTIP, freeze_widgets
from .excel_importer import parse_excel, verify_schema, ImportPreviewWindow
from .import_template import download_import_template
from .excel_exporter import (
    EXPORT_FORMATS,
    format_available,
    export_all_chunks,
    count_active_all,
    export_boq,
    export_boq_pdf,
    BOQ_FORMATS,
)
from .widgets.foundation import FoundationWidget
from .widgets.super_structure import SuperStructureWidget
from .widgets.substructure import SubStructureWidget
from .widgets.misc_widget import MiscWidget
from .widgets.trash_tab import TrashTabWidget
from .widgets.summary import StructureSummaryWidget


_PAGES = [
    ("Foundation", "str_foundation"),
    ("Sub-Structure", "str_sub_structure"),
    ("Super-Structure", "str_super_structure"),
    ("Miscellaneous", "str_misc"),
]


class _ExcelParseWorker(QThread):
    """Runs parse_excel + verify_schema off the main thread."""

    finished = Signal(dict)  # emits verified parsed data
    error = Signal(str)  # emits error message string

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self._path = path

    def run(self):
        try:
            result = parse_excel(self._path)
            if not result["materials"]:
                self.error.emit("empty")
                return
            result["materials"] = verify_schema(result["materials"])
            self.finished.emit(result)
        except Exception as exc:
            self.error.emit(str(exc))


class _TrashBadgeButton(QWidget):
    """Action button for Trash Bin with an overlapping count badge.

    All styling (base, surface_mid, text_secondary, info, success)
    dynamically reads YAML theme tokens via get_token().
    """
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._count = 0
        self._is_back_mode = False

        self.btn = QPushButton(self)
        self.btn.clicked.connect(self.clicked)
        self.btn.setCursor(Qt.PointingHandCursor)

        self.badge = QLabel(self)
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.badge.hide()

        self._update_geometry()
        self.apply_theme()

    def set_count(self, count: int):
        self._count = count
        if self._is_back_mode or count <= 0:
            self.badge.hide()
        else:
            text = str(count) if count < 100 else "99+"
            self.badge.setText(text)
            w = 18 if len(text) <= 1 else max(18, 10 + len(text) * 7)
            self.badge.setFixedSize(w, 18)
            bx = 36 - (w // 2)
            self.badge.move(bx, 0)
            self.badge.show()

    def set_back_mode(self, is_back: bool):
        self._is_back_mode = is_back
        self._update_geometry()
        self.apply_theme()
        if is_back:
            self.badge.hide()
        else:
            self.set_count(self._count)

    def _update_geometry(self):
        if self._is_back_mode:
            self.setFixedSize(124, 44)
            self.btn.setFixedSize(124, 36)
            self.btn.move(0, 4)
            self.btn.setText("Back to Work")
            self.btn.setIcon(make_icon("restore", color=get_token("success")))
            self.btn.setIconSize(QSize(16, 16))
            self.btn.setToolTip("Return to Construction Works Data")
        else:
            self.setFixedSize(50, 44)
            self.btn.setFixedSize(36, 36)
            self.btn.move(0, 4)
            self.btn.setText("")
            self.btn.setIcon(make_icon("trash-outline", color=get_token("text_secondary")))
            self.btn.setIconSize(QSize(15, 15))
            self.btn.setToolTip("View Trash Bin")

    def apply_theme(self):
        border_col = get_token("surface_mid")
        base_col = get_token("base")
        hover_col = get_token("surface")
        press_col = get_token("surface_pressed")
        text_sec = get_token("text_secondary")
        success_col = get_token("success")
        info_col = get_token("info")

        if self._is_back_mode:
            self.btn.setIcon(make_icon("restore", color=success_col))
            self.btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {base_col};
                    border: 1px solid {border_col};
                    border-radius: 8px;
                    color: {success_col};
                    font-weight: 600;
                    font-size: 12px;
                    padding: 0 10px;
                    min-height: 0px;
                }}
                QPushButton:hover {{
                    background-color: {hover_col};
                }}
                QPushButton:pressed {{
                    background-color: {press_col};
                }}
            """)
        else:
            self.btn.setIcon(make_icon("trash-outline", color=text_sec))
            self.btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {base_col};
                    border: 1px solid {border_col};
                    border-radius: 8px;
                    padding: 0px;
                    margin: 0px;
                    min-height: 0px;
                }}
                QPushButton:hover {{
                    background-color: {hover_col};
                }}
                QPushButton:pressed {{
                    background-color: {press_col};
                }}
            """)
            self.badge.setStyleSheet(f"""
                QLabel {{
                    background-color: {info_col};
                    color: #ffffff;
                    font-size: 11px;
                    font-weight: bold;
                    border-radius: 9px;
                    min-height: 18px;
                    max-height: 18px;
                }}
            """)

    def setText(self, text: str):
        if "Back" in text:
            self.set_back_mode(True)
        elif text == "🗑️" or not text:
            self.set_back_mode(False)

    def setStyleSheet(self, style: str):
        if not style:
            self.apply_theme()


class StructureTabView(QWidget):
    tab_changed = Signal(str)  # emits the tab name when user clicks a tab

    def __init__(self, controller=None, on_step=None):
        super().__init__()
        self.setObjectName("StructureTabView")  # For identification in Manager
        self.controller = controller
        self._loaded = False
        self._before_trash = 0  # content_stack page to go back to from Trash
        if controller and hasattr(controller, "project_loaded"):
            controller.project_loaded.connect(self._on_project_reloaded)

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(24, 20, 24, 16)
        self.main_layout.setSpacing(16)

        # --- TOP AREA ---
        self.top_area = top_area = QWidget()
        top_layout = QHBoxLayout(top_area)
        top_layout.setContentsMargins(0, 0, 0, 0)
        # Trash button widget is 44px tall (button centred, 4px above/below for the count badge);
        # keep the row at least that tall so the button isn't clipped.
        top_area.setMinimumHeight(44)

        region_info = QVBoxLayout()
        region_info.setContentsMargins(0, 0, 0, 0)
        region_info.setSpacing(2)
        title_lbl = make_section_label("Construction Works Data", pad_top=4, pad_bottom=0)
        region_info.addWidget(title_lbl)
        top_layout.addLayout(region_info)

        top_layout.addStretch()

        # Action Buttons - Segmented Pill Container (Import & Export)
        self.action_pill = QFrame()
        self.action_pill.setObjectName("actionPill")
        self.action_pill.setFixedHeight(36)
        pill_layout = QHBoxLayout(self.action_pill)
        pill_layout.setContentsMargins(4, 2, 4, 2)
        pill_layout.setSpacing(4)

        self.excel_btn = QPushButton("Import")
        self.excel_btn.setCursor(Qt.PointingHandCursor)
        self.excel_btn.setIconSize(QSize(16, 16))
        self.excel_btn.setFixedHeight(30)
        self.excel_btn.setToolTip("Import structure data from Excel (.xlsx, .xls, .ods)")
        import_menu = QMenu(self.excel_btn)
        import_menu.addAction("Import from file (Excel / ODS)", self._open_excel_import)
        import_menu.addAction("Download blank template (Excel / ODS)",
                              lambda: download_import_template(self))
        self.excel_btn.setMenu(import_menu)

        self.pill_divider = QFrame()
        self.pill_divider.setFixedWidth(1)
        self.pill_divider.setFixedHeight(18)

        self.download_btn = QPushButton("Export")
        self.download_btn.setCursor(Qt.PointingHandCursor)
        self.download_btn.setIconSize(QSize(16, 16))
        self.download_btn.setFixedHeight(30)
        self.download_btn.setToolTip("Export structure data")
        export_menu = QMenu(self.download_btn)
        export_menu.addAction("Data sheet (Excel / ODS), can be re-imported", lambda: self._download_excel(False))
        export_menu.addAction("Bill of Quantities (PDF / Excel / ODS)", lambda: self._download_excel(True))
        self.download_btn.setMenu(export_menu)

        pill_layout.addWidget(self.excel_btn)
        pill_layout.addWidget(self.pill_divider, 0, Qt.AlignVCenter)
        pill_layout.addWidget(self.download_btn)

        # Trash Button with Count Badge
        self.trash_btn = _TrashBadgeButton()

        top_layout.addWidget(self.action_pill, 0, Qt.AlignVCenter)
        top_layout.addWidget(self.trash_btn, 0, Qt.AlignVCenter)

        self._apply_theme_colors()
        theme_manager().theme_changed.connect(self._apply_theme_colors)

        self.main_layout.addWidget(top_area)

        # --- CONTENT AREA (Tabs + Trash View) ---
        self.content_stack = QStackedWidget()

        # 1. Active Tabs
        self.tab_view = QTabWidget()

        # on_step(tab_name, k, total) reports each sub-tab before it is built,
        # so the loading UI can say what is happening during this long call.
        def _step(name, k):
            if on_step:
                on_step(name, k, 4)

        _step("Foundation", 1)
        self.foundation_tab = FoundationWidget(controller=controller)
        _step("Sub-Structure", 2)
        self.substructure_tab = SubStructureWidget(controller=controller)
        _step("Super-Structure", 3)
        self.superstructure_tab = SuperStructureWidget(controller=controller)
        _step("Miscellaneous", 4)
        self.misc_tab = MiscWidget(controller=controller)

        self.tab_view.addTab(self.foundation_tab, "Foundation")
        self.tab_view.addTab(self.substructure_tab, "Sub-Structure")
        self.tab_view.addTab(self.superstructure_tab, "Super-Structure")
        self.tab_view.addTab(self.misc_tab, "Miscellaneous")
        for i, tab in enumerate((self.foundation_tab, self.substructure_tab, self.superstructure_tab, self.misc_tab)):
            tab.set_section_name(self.tab_view.tabText(i))

        # 2. Trash View
        self.trash_view = TrashTabWidget(controller=controller)

        self.content_stack.addWidget(self.tab_view)  # Index 0
        self.content_stack.addWidget(self.trash_view)  # Index 1

        # 3. Summary: its own page (opened from the sidebar), no tab bar
        self.summary_tab = StructureSummaryWidget(controller=controller)
        self.content_stack.addWidget(self.summary_tab)  # Index 2

        self.main_layout.addWidget(self.content_stack)

        # --- CONNECTIONS ---
        for tab in (self.foundation_tab, self.substructure_tab, self.superstructure_tab, self.misc_tab):
            tab.total_changed.connect(self._save_str_summary)

        self.trash_btn.clicked.connect(self.toggle_trash_view)
        self.tab_view.currentChanged.connect(self._on_tab_changed)
        self.summary_tab.export_requested.connect(lambda ext: self._download_excel(True, ext))
        self.summary_tab.open_requested.connect(self._open_from_summary)

    def _apply_theme_colors(self):
        """Applies theme colors from active YAML palette tokens to the action buttons."""
        border_col = get_token("surface_mid")
        base_col = get_token("base")
        hover_col = get_token("surface")
        press_col = get_token("surface_pressed")
        text_col = get_token("text")
        success_col = get_token("success")
        warning_col = get_token("warning")

        self.action_pill.setStyleSheet(f"""
            QFrame#actionPill {{
                background-color: {base_col};
                border: 1px solid {border_col};
                border-radius: 8px;
            }}
            QPushButton {{
                background: transparent;
                border: none;
                border-radius: 6px;
                padding: 0px 16px;
                font-size: 13px;
                font-weight: 500;
                color: {text_col};
                min-height: 0px;
                height: 30px;
            }}
            QPushButton::menu-indicator {{
                image: none;
                width: 0px;
            }}
            QPushButton:hover {{
                background-color: {hover_col};
            }}
            QPushButton:pressed {{
                background-color: {press_col};
            }}
        """)
        self.excel_btn.setIcon(make_icon("download", color=success_col))
        self.download_btn.setIcon(make_icon("upload", color=warning_col))
        self.pill_divider.setStyleSheet(f"background-color: {border_col}; border: none;")
        self.trash_btn.apply_theme()

    def _save_str_summary(self):
        if not self.controller or not self.controller.engine:
            return

        def _tab_data(tab) -> dict:
            return {
                "total":      getattr(tab, "_computed_total",      0.0),
                "items":      getattr(tab, "_computed_count",       0),
                "components": getattr(tab, "_computed_components",  0),
            }

        foundation    = _tab_data(self.foundation_tab)
        substructure  = _tab_data(self.substructure_tab)
        super_str     = _tab_data(self.superstructure_tab)
        misc          = _tab_data(self.misc_tab)

        self.controller.engine.stage_update(chunk_name="str_summary", data={
            "foundation":      foundation,
            "substructure":    substructure,
            "super_structure": super_str,
            "misc":            misc,
            "grand_total":     foundation["total"] + substructure["total"] + super_str["total"] + misc["total"],
            "total_items":     foundation["items"] + substructure["items"] + super_str["items"] + misc["items"],
        })

        # Every tab's summary line shows the project total just saved above.
        for tab in (self.foundation_tab, self.substructure_tab, self.superstructure_tab, self.misc_tab):
            tab.refresh_summary()

    def on_refresh(self):
        """Refreshes all active tabs and updates the global trash count."""
        # SAFETY GUARD: Ensure controller and engine are ready before fetching
        if (
            not self.controller
            or not hasattr(self.controller, "engine")
            or not self.controller.engine
        ):
            return

        # Refresh all nested managers (this triggers their fetch_chunk calls).
        # Slow on big projects - say which part is being built.
        with busy_status(self) as step:
            for name, tab in (("Foundation", self.foundation_tab),
                              ("Sub-Structure", self.substructure_tab),
                              ("Super-Structure", self.superstructure_tab),
                              ("Miscellaneous", self.misc_tab)):
                step(f"Loading Construction Works: {name}…")
                tab.on_refresh()

        # Update the counter whenever the main view refreshes
        self.update_trash_count()

        # If we are looking at the trash stack, refresh that too
        if self.content_stack.currentIndex() == 1:
            self.trash_view.on_refresh()

    def refresh_trash_only(self):
        """Lightweight refresh for trash operations."""
        if self.content_stack.currentIndex() == 1:
            self.trash_view.on_refresh()
        self.update_trash_count()

    def refresh_tab_by_chunk(self, chunk_id: str):
        """Refreshes only the tab associated with a specific chunk ID."""
        mapping = {
            "str_foundation": self.foundation_tab,
            "str_sub_structure": self.substructure_tab,
            "str_super_structure": self.superstructure_tab,
            "str_misc": self.misc_tab,
        }
        tab = mapping.get(chunk_id)
        if tab:
            tab.on_refresh()
        self.update_trash_count()

    def showEvent(self, event):
        """Qt event triggered when the widget is shown."""
        super().showEvent(event)
        if not self._loaded:
            self.on_refresh()
            self._loaded = True

    def _on_project_reloaded(self):
        self._loaded = False
        if self.isVisible():
            self.on_refresh()
            self._loaded = True

    def toggle_trash_view(self):
        """Swaps between normal tabs and the Trash list."""
        if self.content_stack.currentIndex() != 1:
            self._before_trash = self.content_stack.currentIndex()
            self.trash_view.on_refresh()
            self.content_stack.setCurrentIndex(1)
            self.action_pill.setVisible(False)
            self.trash_btn.set_back_mode(True)
        else:
            self.content_stack.setCurrentIndex(self._before_trash)
            self.action_pill.setVisible(True)
            self.trash_btn.set_back_mode(False)

        self.update_trash_count()

    def update_trash_count(self):
        """Calculates total trashed items and updates the badge count."""
        if not self.controller or not self.controller.engine:
            return

        total_count = 0
        chunks = [
            "str_foundation",
            "str_sub_structure",
            "str_super_structure",
            "str_misc",
        ]

        for chunk_id in chunks:
            data = self.controller.engine.fetch_chunk(chunk_id) or {}
            for group_name, items in data.items():
                for item in items:
                    if item.get("state", {}).get("in_trash"):
                        total_count += 1

        self.trash_btn.set_count(total_count)

    def _open_excel_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select File",
            "",
            "All Supported (*.xlsx *.xls *.ods);;Excel Files (*.xlsx *.xls);;OpenDocument Spreadsheet (*.ods)",
        )
        if not path:
            return

        self.excel_btn.setEnabled(False)
        self.excel_btn.setText("Parsing…")

        self._excel_worker = _ExcelParseWorker(path, parent=self)
        self._excel_worker.finished.connect(self._on_excel_parsed)
        self._excel_worker.error.connect(self._on_excel_error)
        self._excel_worker.start()

    def _on_excel_parsed(self, result: dict):
        self.excel_btn.setEnabled(True)
        self.excel_btn.setText("Import")

        materials = result["materials"]
        metadata = result.get("metadata", [])

        # Warn about sheets routed to Misc
        fallback_sheets = [
            s
            for s, rows in materials.items()
            if rows and rows[0].get("_is_fallback_chunk")
        ]
        if fallback_sheets:
            names = ", ".join(f'"{s}"' for s in fallback_sheets)
            QMessageBox.information(
                self,
                "Unrecognised Sheet(s)",
                f"These sheets didn't match a known category and will be added to <b>Misc</b>:<br><br>{names}",
            )

        preview = ImportPreviewWindow(materials, manager=self.foundation_tab, metadata=metadata, parent=self)
        preview.showMaximized()
        if preview.exec():
            self.on_refresh()

    def _on_excel_error(self, msg: str):
        self.excel_btn.setEnabled(True)
        self.excel_btn.setText("Import")
        if msg == "empty":
            QMessageBox.warning(
                self, "Empty File", "No data found in the selected file."
            )
        else:
            QMessageBox.critical(self, "Parse Error", msg)

    def _download_excel(self, boq: bool = False, ext: str = ""):
        if not self.controller or not self.controller.engine:
            QMessageBox.warning(self, "No Project", "Open a project before exporting.")
            return

        if count_active_all(self.controller.engine) == 0:
            QMessageBox.information(
                self,
                "Nothing to Export",
                "No active materials found.\nAdd materials first, or restore items from Trash.",
            )
            return

        available_fmts = [
            f for f in (BOQ_FORMATS if boq else EXPORT_FORMATS)
            if format_available(f)[0] or f.get("binary")
        ]
        if ext:  # format already chosen (Summary's Export BOQ)
            available_fmts = [f for f in available_fmts if f["ext"] == ext] or available_fmts
        file_filter = ";;".join(f["filter"] for f in available_fmts)

        import datetime as _dt, re
        gi = self.controller.engine.fetch_chunk("general_info") or {}
        _proj = gi.get("project_name", "").strip()
        _safe = re.sub(r'[\\/:*?"<>|]+', "_", _proj) if _proj else "construction_works"
        _default_name = f"{_safe}{'_BOQ' if boq else ''}_{_dt.date.today().isoformat()}"
        # Open in Documents like every other export (a bare name opens in the cwd).
        _default_name = os.path.join(
            QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation), _default_name)

        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save Bill of Quantities" if boq else "Save Construction Works Data",
            _default_name,
            file_filter,
        )
        if not path:
            return

        fmt = next((f for f in available_fmts if f["filter"] == selected_filter), available_fmts[0])
        if not path.endswith(fmt["ext"]):
            path += fmt["ext"]

        self._set_exporting(True)
        QApplication.processEvents()  # show "Exporting…" before the export blocks
        try:
            if boq and fmt["ext"] == ".pdf":
                export_boq_pdf(self.controller, path)
                msg = "Bill of Quantities exported."
            elif boq:
                total = export_boq(self.controller.engine, path)
                msg = f"{total} item(s) exported to the Bill of Quantities."
            else:
                total, sheets = export_all_chunks(self.controller.engine, path, fmt)
                msg = f"{total} item(s) exported across {len(sheets)} sheet(s)."
            self._set_exporting(False)
            QMessageBox.information(
                self, "Export Complete", f"{msg}\n\nFile saved to:\n{path}"
            )
            # Bill of Quantities: open the file once the user clicks OK.
            if boq and os.path.exists(path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            self._set_exporting(False)
            QMessageBox.critical(self, "Export Error", str(exc))

    def _set_exporting(self, busy: bool):
        """Both Export buttons (toolbar and Summary) disabled and
        reading "Exporting…" while an export runs."""
        self.download_btn.setEnabled(not busy)
        self.download_btn.setText("Exporting…" if busy else "  Export")
        self.summary_tab.set_exporting(busy)

    def freeze(self, frozen: bool = True):
        freeze_widgets(frozen, self.excel_btn)
        for tab in (
            self.foundation_tab,
            self.substructure_tab,
            self.superstructure_tab,
            self.misc_tab,
        ):
            if hasattr(tab, "freeze"):
                tab.freeze(frozen)

    def open_fix(self, target: str):
        """Results "Fix Warnings" for a "Construction Works Data — <target>"
        card: "Trash" opens the Trash view (the tab is already selected
        for a tab card)."""
        if target == "Trash" and self.content_stack.currentIndex() != 1:
            self.toggle_trash_view()

    def validate_tabs(self) -> dict[str, dict]:
        """
        Called by OutputsPage when Validate is clicked; one entry per tab
        with issues, keyed by tab name (as in the sidebar), plus one
        "Trash" entry for all tabs.

        Warns when a tab's cost is zero, saying why (empty / all in the
        Trash / every rate 0), and, once, how many items are in the Trash
        and in which tabs (excluded from calculations).
        """
        if not self.controller or not self.controller.engine:
            return {}

        per_tab = {}
        trash_by_tab = []
        total = 0
        for page_name, chunk_id in _PAGES:
            chunk_data = self.controller.engine.fetch_chunk(chunk_id) or {}
            page_total = 0.0
            trash_count = 0
            active_count = 0

            for comp_name, items in chunk_data.items():
                for item in items:
                    if item.get("state", {}).get("in_trash", False):
                        trash_count += 1
                        continue
                    active_count += 1
                    v = item.get("values", {})
                    qty = float(v.get("quantity") or 0)
                    rate = float(v.get("rate") or 0)
                    page_total += qty * rate

            if page_total == 0.0:
                if active_count:
                    msg = "Total cost is 0 - every material has rate 0"
                elif trash_count == 1:
                    msg = "No active materials - the 1 material is in the Trash"
                elif trash_count:
                    msg = f"No active materials - all {trash_count} are in the Trash"
                else:
                    msg = "No materials added"
                per_tab[page_name] = {"errors": [], "warnings": [msg]}
            if trash_count > 0:
                trash_by_tab.append(f"{page_name}: {trash_count}")
                total += trash_count

        if trash_by_tab:
            per_tab["Trash"] = {"errors": [], "warnings": [
                f"1 material in the Trash is excluded from cost calculations"
                if total == 1 else
                f"{total} materials in the Trash are excluded from cost calculations",
                *trash_by_tab,
            ]}
        return per_tab

    def validate(self) -> dict:
        warnings = []
        for name, res in self.validate_tabs().items():
            warnings.extend(f"{name}: {msg}" for msg in res["warnings"])
        return {"errors": [], "warnings": warnings}

    def get_data(self) -> dict:
        """
        Called by OutputsPage when Proceed with Calculation is clicked.

        Returns a single dict with raw items per tab, component-wise totals,
        page-wise totals, and the overall grand total.
        """

        pages_data = {}
        grand_total = 0.0

        if self.controller and self.controller.engine:
            for page_name, chunk_id in _PAGES:
                chunk_data = self.controller.engine.fetch_chunk(chunk_id) or {}
                page_total = 0.0
                components = {}

                for comp_name, items in chunk_data.items():
                    comp_total = 0.0
                    active_items = []
                    for item in items:
                        if item.get("state", {}).get("in_trash", False):
                            continue
                        v = item.get("values", {})
                        qty = float(v.get("quantity", 0) or 0)
                        rate = float(v.get("rate", 0) or 0)
                        item_total = qty * rate
                        comp_total += item_total
                        active_items.append({**item, "total": item_total})
                    components[comp_name] = {
                        "items": active_items,
                        "total": comp_total,
                    }
                    page_total += comp_total

                pages_data[page_name] = {
                    "components": components,
                    "total": page_total,
                }
                grand_total += page_total

        return {
            "chunk": "construction_work_data",
            "data": {
                **pages_data,
                "grand_total": grand_total,
            },
        }

    def _open_from_summary(self, tab_name: str, comp_name: str, data_index: int):
        """Summary double-click: go to the item's tab and select its row."""
        self.select_tab(tab_name)
        self.tab_changed.emit(tab_name)  # move the sidebar highlight off Summary
        self.tab_view.currentWidget().focus_item(comp_name, data_index)

    def _on_tab_changed(self, index: int):
        name = self.tab_view.tabText(index)
        self.tab_changed.emit(name)

    def reset_view(self):
        """Resets the view to normal tabs (exits Trash view)."""
        if self.content_stack.currentIndex() == 1:
            self.content_stack.setCurrentIndex(0)
            self.action_pill.setVisible(True)
            self.trash_btn.set_back_mode(False)
            self.update_trash_count()

    def _set_summary_header(self, on: bool):
        """Summary page: no top bar (title, Import/Export, Trash)."""
        self.top_area.setVisible(not on)

    def select_tab(self, name: str):
        """External helper to switch tabs (e.g., from a Sidebar)."""
        mapping = {
            "Foundation": 0,
            "Sub-Structure": 1,
            "Super-Structure": 2,
            "Miscellaneous": 3,
        }
        idx = mapping.get(name)
        if name == "Summary":
            self.content_stack.setCurrentIndex(2)
            self._set_summary_header(True)
        elif idx is not None:
            self.content_stack.setCurrentIndex(0)
            self._set_summary_header(False)
            self.action_pill.setVisible(True)
            self.trash_btn.set_back_mode(False)
            self.tab_view.setCurrentIndex(idx)
            self.update_trash_count()


