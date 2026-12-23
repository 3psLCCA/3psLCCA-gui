import os
import sys
import time

from PySide6.QtCore import Qt, QRect, QSize, QEvent, QPoint, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QGraphicsDropShadowEffect,
    QLabel,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPushButton,
    QSplitter,
    QSplitterHandle,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPalette, QKeySequence, QShortcut

from three_ps_lcca_gui.gui.components.utils.icons import make_icon, make_icon_btn
from three_ps_lcca_gui.gui.theme import (
    FS_SM, FS_MD, FS_MD,
    FW_NORMAL, FW_MEDIUM, FW_SEMIBOLD,
    SP4,
)
from three_ps_lcca_gui.gui.styles import font as _f
from PySide6.QtWidgets import QToolTip
from three_ps_lcca_gui.gui.version import VERSION
from three_ps_lcca_gui.gui.devmode import setup_dev_menu
from three_ps_lcca_gui.gui.project_controller import ProjectController
from three_ps_lcca_gui.core.safechunk_engine import RECOVER_WARNING, ChunkStatus, FaultCode, FaultLevel
from three_ps_lcca_gui.gui.components.snackbar import Snackbar, breakable
from three_ps_lcca_gui.gui.components.utils.system_open import open_path
from three_ps_lcca_gui.gui.themes import get_token, theme_manager
from three_ps_lcca_gui.gui.components.home_page import HomePage
from three_ps_lcca_gui.gui.components.logs import Logs
from three_ps_lcca_gui.gui import error_handler
from three_ps_lcca_gui.gui.components.outputs.outputs_page import OutputsPage
from three_ps_lcca_gui.gui.components.global_info.main import GeneralInfo
from three_ps_lcca_gui.gui.components.bridge_data.main import BridgeData
from three_ps_lcca_gui.gui.components.structure.main import StructureTabView
from three_ps_lcca_gui.gui.components.structure.import_template import download_import_template
from three_ps_lcca_gui.gui.components.traffic_data.main import TrafficData
from three_ps_lcca_gui.gui.components.financial_data.main import FinancialData
from three_ps_lcca_gui.gui.components.carbon_emission.main import CarbonEmissionTabView
from three_ps_lcca_gui.gui.components.maintenance.main import Maintenance
from three_ps_lcca_gui.gui.components.end_of_life.main import EndOfLife
from three_ps_lcca_gui.gui.components.demolition.main import Demolition
from three_ps_lcca_gui.gui.components.utils.validation_helpers import set_lock_tooltip_target
from three_ps_lcca_gui.gui.components.utils.doc_handler import open_glossary
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine
from PySide6.QtWidgets import QDialog, QFormLayout, QVBoxLayout, QLabel, QPushButton
from three_ps_lcca_gui.gui.components.blob_manager import BlobManagerDialog
from three_ps_lcca_gui.gui.components.checkpoint_dialog import SaveCheckpointDialog, CheckpointManagerDialog
from three_ps_lcca_gui.gui.components.notifications_panel import NotificationsPanel
from three_ps_lcca_gui.gui.components.utils.export_file import export_file
from three_ps_lcca_gui.gui.components.utils.export import (
    export_all_data_json, export_inputs_json, export_results_json)
from three_ps_lcca_gui.gui._CONFIG import DEV_MODE, FLUSH_MODE
from three_ps_lcca_gui.launcher import report_running_session
try:
    from three_ps_lcca_gui.gui._CONFIG import COMPARISON_MODE
except ImportError:
    COMPARISON_MODE = True
if FLUSH_MODE:
    from three_ps_lcca_gui.gui.flush import flush_project_window
if DEV_MODE:
    from three_ps_lcca_gui.gui.sys_tracker import SysTracker
import shutil
import logging

# Every chunk the pages save into. The pages read each other's data
# (currency, units, traffic), so one lost chunk (saved, but no copy can be
# read) blocks the whole project: a page built on {} could crash, and its
# first save would write over the damaged files (CORE_UPDATE_TODO §7)
PROJECT_CHUNKS = (
    "general_info", "bridge_data", "str_component_registry", "str_foundation",
    "str_sub_structure", "str_super_structure", "str_misc", "transport_data",
    "traffic_and_road_data", "financial_data", "machinery_emissions_data",
    "diversion_emissions", "social_cost_data", "maintenance_data", "demolition_data",
)

log = logging.getLogger("project_window")

_GUI_DIR = os.path.abspath(os.path.dirname(__file__))
_ASSETS_DIR = os.path.join(_GUI_DIR, "assets")


# ── Sidebar tree definition ───────────────────────────────────────────────────

SIDEBAR_TREE = {
    "General Information": {},
    "Bridge Data": {},
    "Input Parameters": {
        "Construction Works Data": [
            "Foundation",
            "Sub-Structure",
            "Super-Structure",
            "Miscellaneous",
            "Summary",
        ],
        "Traffic Data": [],
        "Financial Data": [],
        "Carbon Emissions Data": [
            "Social Cost of Carbon",
            "Material Emissions",
            "Transportation Emissions",
            "Machinery/Equipment Emissions",
            "Traffic Rerouting Emissions",
        ],
        "Maintenance and Repair": [],
        "End-of-life": [],
        "Demolition": [],
    },
    "Results": {},
}


# ── Responsive breakpoints ───────────────────────────────────────────────────
_LARGE_SCREEN_WIDTH = 1000  # On screens wider than this, sidebar toggle lives in File menu

# ── Sidebar tree ──────────────────────────────────────────────────────────────

_V_PAD = 1   # vertical padding per side
_H_PAD = 10  # left text indent
_ACCENT_W = 3   # width of the left accent bar in px
_ICON_SIZE = 16
_ICON_GAP = 6

# Material icon name for each sidebar item (top-level and section-level only)
_SIDEBAR_ICONS: dict[str, str] = {
    "General Information":    "info",
    "Bridge Data":            "layers",
    "Input Parameters":       "folder",
    "Construction Works Data": "build",
    "Traffic Data":           "truck",
    "Financial Data":         "cash",
    "Carbon Emissions Data":   "cloud",
    "Maintenance and Repair": "settings",
    "End-of-life":            "autorenew",
    "Demolition":             "delete",
    "Results":                "bar-chart",
}


class _SidebarDelegate(QStyledItemDelegate):
    """Owns text-column painting: padding, text color. Background is handled
    by _SidebarTree.drawRow so we only need to paint text here."""

    def sizeHint(self, option, index):
        base = super().sizeHint(option, index)
        depth = 0
        p = index.parent()
        while p.isValid():
            depth += 1
            p = p.parent()
        pad = _V_PAD if depth < 2 else _V_PAD + 3
        return QSize(base.width(), base.height() + pad * 2)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        # Query tree directly - option.state may be stripped by drawRow
        tree = self.parent()
        item = tree.itemFromIndex(index) if tree else None
        is_sel = bool(item and item in tree.selectedItems())

        option.state &= ~(
            QStyle.State_Selected | QStyle.State_MouseOver | QStyle.State_HasFocus
        )

        painter.save()

        depth = 0
        p = index.parent()
        while p.isValid():
            depth += 1
            p = p.parent()

        # Font by depth - size stays at FS_MD; weight carries the hierarchy
        # Bump weight if selected
        if depth == 0:
            painter.setFont(_f(FS_MD, FW_SEMIBOLD if is_sel else FW_MEDIUM))
        elif depth == 1:
            painter.setFont(_f(FS_MD, FW_SEMIBOLD if is_sel else FW_MEDIUM))
        else:
            painter.setFont(_f(FS_MD, FW_MEDIUM if is_sel else FW_NORMAL))

        # Text colour - PRIMARY on selected, normal otherwise
        text_col = QColor(get_token("primary")
                          ) if is_sel else option.palette.windowText().color()
        painter.setPen(text_col)

        extra = 28 if depth >= 2 else 0
        x = option.rect.left() + _H_PAD + extra + (_ACCENT_W if is_sel else 0)

        # Icon
        icon: QIcon = index.data(Qt.DecorationRole)
        if icon and not icon.isNull():
            iy = option.rect.top() + (option.rect.height() - _ICON_SIZE) // 2
            icon.paint(painter, QRect(
                x, iy, _ICON_SIZE, _ICON_SIZE), Qt.AlignCenter)
            x += _ICON_SIZE + _ICON_GAP

        # Text
        text = index.data(Qt.DisplayRole)
        if text:
            text_rect = QRect(x, option.rect.top() + _V_PAD,
                              option.rect.right() - x - SP4,
                              option.rect.height() - _V_PAD * 2)
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, text)

        painter.restore()


class _SidebarTree(QTreeWidget):
    """
    QTreeWidget subclass that overrides drawRow() and drawBranches() -
    the only two methods that own the full row width including the
    indentation/branch zone. The delegate only handles text after we've
    painted the correct background across the entire row.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setItemDelegate(_SidebarDelegate(self))
        self.setRootIsDecorated(True)
        self.setIndentation(16)
        self._refresh_theme()
        theme_manager().theme_changed.connect(self._refresh_theme)

    def _refresh_theme(self):
        # Sync Base/AlternateBase → Window so the viewport background matches
        p = self.palette()
        p.setColor(QPalette.Base, p.color(QPalette.Window))
        p.setColor(QPalette.AlternateBase, p.color(QPalette.Window))
        # Keep Highlight neutral - we paint selection ourselves
        p.setColor(QPalette.Highlight, p.color(QPalette.Window))
        p.setColor(QPalette.HighlightedText, p.color(QPalette.WindowText))
        self.setPalette(p)
        self.viewport().update()

    def _row_state(self, index):
        """Return (is_selected, is_hovered) for a model index."""
        item = self.itemFromIndex(index)
        is_sel = item in self.selectedItems()
        is_hovered = index == self.indexAt(
            self.viewport().mapFromGlobal(self.cursor().pos())
        )
        return is_sel, is_hovered

    def drawRow(self, painter: QPainter, option, index):
        """Pre-paint full-width background, strip Qt states, then let Qt draw
        content on top. Accent bar is drawn last so it's never overwritten."""
        is_sel, is_hovered = self._row_state(index)
        full = option.rect

        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.palette().window())
        painter.drawRect(full)
        if is_hovered and not is_sel:
            tint = QColor(get_token("primary"))
            tint.setAlpha(11)
            painter.setBrush(tint)
            painter.drawRect(full)
        if is_sel:
            tint = QColor(get_token("primary"))
            tint.setAlpha(22)
            painter.setBrush(tint)
            painter.drawRect(full)
        painter.restore()

        # Strip selection/hover so Qt doesn't repaint with its own highlight
        option.state &= ~(QStyle.State_Selected |
                          QStyle.State_MouseOver | QStyle.State_HasFocus)
        super().drawRow(painter, option, index)

        if is_sel:
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(get_token("primary")))
            painter.drawRect(full.left(), full.top(), _ACCENT_W, full.height())
            painter.restore()

    def drawBranches(self, painter: QPainter, rect: QRect, index):
        """Background already painted by drawRow; just draw the expand arrows."""
        super().drawBranches(painter, rect, index)


# ── Hover-highlight splitter ──────────────────────────────────────────────────


class _HoverHandle(QSplitterHandle):
    """
    Splitter handle that draws a 2px green accent line on hover/drag -
    identical visual language to VS Code's panel resize handles.
    """

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._hovered = False

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        r = self.rect()

        painter.fillRect(r, self.palette().window())
        painter.setPen(Qt.NoPen)
        if self._hovered:
            painter.setBrush(QColor(get_token("primary")))
        else:
            painter.setBrush(QColor(get_token("primary", "pressed")))

        if self.orientation() == Qt.Horizontal:
            painter.drawRect((r.width() - 2) // 2, 0, 2, r.height())
        else:
            painter.drawRect(0, (r.height() - 2) // 2, r.width(), 2)

        painter.end()


class _HoverSplitter(QSplitter):
    """QSplitter that uses _HoverHandle for all its handles."""

    def createHandle(self):
        return _HoverHandle(self.orientation(), self)


class _SidebarDrawerOverlay(QWidget):
    """Floating overlay drawer that hosts the sidebar on top of the page for compact screens."""

    def __init__(self, parent=None, on_close=None):
        super().__init__(parent)
        self.on_close = on_close
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setVisible(False)

        self._drawer_width = 260
        self._scrim_color = QColor(0, 0, 0, 85)

        self.drawer_widget = QWidget(self)
        self.drawer_widget.setObjectName("sidebar_drawer")

        shadow = QGraphicsDropShadowEffect(self.drawer_widget)
        shadow.setBlurRadius(24)
        shadow.setColor(QColor(0, 0, 0, 70))
        shadow.setOffset(4, 0)
        self.drawer_widget.setGraphicsEffect(shadow)

        self.drawer_layout = QVBoxLayout(self.drawer_widget)
        self.drawer_layout.setContentsMargins(0, 0, 0, 0)
        self.drawer_layout.setSpacing(0)

        self._update_theme()
        if hasattr(theme_manager(), "theme_changed"):
            theme_manager().theme_changed.connect(self._update_theme)

    def _update_theme(self):
        border_col = get_token("border", "default")
        bg_col = get_token("surface") or get_token("base")
        self.drawer_widget.setStyleSheet(
            f"#sidebar_drawer {{"
            f"  background: {bg_col};"
            f"  border-right: 1px solid {border_col};"
            f"}}"
        )

    def attach_sidebar(self, sidebar_widget):
        if sidebar_widget.parent() != self.drawer_widget:
            self.drawer_layout.addWidget(sidebar_widget)
            sidebar_widget.show()

    def sync_geometry(self, target_rect: QRect):
        self.setGeometry(target_rect)
        self.drawer_widget.setGeometry(0, 0, min(self._drawer_width, self.width()), self.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        r = self.rect()
        scrim_rect = QRect(self._drawer_width, 0, max(0, r.width() - self._drawer_width), r.height())
        if scrim_rect.isValid() and not scrim_rect.isEmpty():
            painter.fillRect(scrim_rect, self._scrim_color)
        painter.end()

    def mousePressEvent(self, event):
        if event.pos().x() > self._drawer_width:
            if callable(self.on_close):
                self.on_close()
            else:
                self.hide()
            event.accept()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if callable(self.on_close):
                self.on_close()
            else:
                self.hide()
            event.accept()
        else:
            super().keyPressEvent(event)


# ── Main window ───────────────────────────────────────────────────────────────


class ProjectWindow(QMainWindow):
    def __init__(self, manager, controller=None):
        super().__init__()
        self.manager = manager

        if controller is not None:
            self.controller = controller
        else:
            self.controller = ProjectController()

        self.project_id = None
        self._needs_initial_landing = False

        if FLUSH_MODE:
            self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("3psLCCA - Home")
        _icon_path = os.path.join(_ASSETS_DIR, "logo", "logo-3psLCCA.ico")
        if os.path.exists(_icon_path):
            self.setWindowIcon(QIcon(_icon_path))
        self.resize(1100, 750)
        self.setMinimumSize(680, 520)

        self.main_stack = QStackedWidget()
        self.setCentralWidget(self.main_stack)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # Save state stays visible; showMessage() only covers it briefly
        self.save_lbl = QLabel()
        self.status_bar.addWidget(self.save_lbl)

        # Add version to the right of the status bar
        self.version_lbl = QLabel(VERSION)
        self.version_lbl.setStyleSheet(
            f"color: {get_token('text_disabled')}; margin-right: 10px;")
        self.status_bar.addPermanentWidget(self.version_lbl)

        self._project_ui_ready = False
        self._opened_anyway = None  # project opened with General Information lost (Open anyway)
        self._setup_home_ui()  # index 0
        # _setup_project_ui() deferred to first show_project_view()

        # ── Controller signals ────────────────────────────────────────────
        self.controller.fault_occurred.connect(self._on_fault)
        self.controller.project_loaded.connect(self._on_project_loaded)
        self.controller.about_to_restore.connect(self._unlock_for_restore)
        self.controller.sync_completed.connect(self._on_saved)
        self.controller.dirty_changed.connect(self._on_dirty_changed)

        theme_manager().theme_changed.connect(self._refresh_lock_btn)

        self.show_home()

    # ── Home screen ───────────────────────────────────────────────────────────

    def _setup_home_ui(self):
        self.home_widget = HomePage(manager=self.manager)
        self.main_stack.addWidget(self.home_widget)  # index 0

    # ── Project view ──────────────────────────────────────────────────────────

    def _setup_project_ui(self):

        self.project_widget = QWidget()
        master_layout = QVBoxLayout(self.project_widget)
        master_layout.setContentsMargins(0, 0, 0, 0)
        master_layout.setSpacing(0)

        # ── Top bar ───────────────────────────────────────────────────────
        top_bar = QWidget()
        top_bar_layout = QHBoxLayout(top_bar)
        top_bar_layout.setContentsMargins(8, 4, 8, 4)
        top_bar_layout.setSpacing(8)
        top_bar.setObjectName("top_bar")

        self.menubar = QMenuBar()

        # ── File menu ─────────────────────────────────────────────────────
        self.menuFile = QMenu("&File", self.menubar)

        action_new = QAction("New Project", self)
        action_new.setShortcut(QKeySequence("Ctrl+Shift+N"))
        action_new.triggered.connect(
            lambda: self.manager.open_project(is_new=True))
        self.menuFile.addAction(action_new)

        action_open = QAction("Open Project", self)
        action_open.setShortcut(QKeySequence("Ctrl+Shift+O"))
        action_open.triggered.connect(self.show_home)
        self.menuFile.addAction(action_open)

        self.menuFile.addSeparator()

        self.actionSave = QAction("Save", self)
        self.actionSave.setShortcut(QKeySequence("Ctrl+S"))
        self.actionSave.triggered.connect(self._save_now)
        self.menuFile.addAction(self.actionSave)

        self.menuFile.addSeparator()

        action_close = QAction("Close Project", self)
        action_close.setShortcut(QKeySequence("Ctrl+W"))
        action_close.triggered.connect(self._close_project)
        self.menuFile.addAction(action_close)

        # ── Project menu ──────────────────────────────────────────────────
        self.menuProject = QMenu("&Project", self.menubar)

        action_info = QAction("Info", self)
        action_info.setShortcut(QKeySequence("Ctrl+I"))
        action_info.triggered.connect(self._show_project_info)
        self.menuProject.addAction(action_info)

        action_rename = QAction("Rename", self)
        action_rename.setShortcut(QKeySequence("F2"))
        action_rename.triggered.connect(self._rename_project)
        self.menuProject.addAction(action_rename)

        action_share = QAction("Share", self)
        action_share.triggered.connect(self._export_project)
        self.menuProject.addAction(action_share)

        self.menuProject.addSeparator()

        self.actionSaveCheckpoint = QAction("Save Checkpoint", self)
        self.actionSaveCheckpoint.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.actionSaveCheckpoint.triggered.connect(self._open_save_checkpoint_dialog)
        self.menuProject.addAction(self.actionSaveCheckpoint)

        self.actionCheckpoints = QAction("View Checkpoints", self)
        self.actionCheckpoints.setShortcut(QKeySequence("Ctrl+Shift+H"))
        self.actionCheckpoints.triggered.connect(self._open_checkpoint_manager_dialog)
        self.menuProject.addAction(self.actionCheckpoints)

        action_recover = QAction("Recover Manifest...", self)
        action_recover.triggered.connect(self._recover_manifest)
        self.menuProject.addAction(action_recover)

        self.menuProject.addSeparator()

        action_wpi = QAction("WPI Editor", self)
        action_wpi.triggered.connect(self._open_wpi_editor)
        self.menuProject.addAction(action_wpi)

        self.menuProject.addSeparator()

        # self.actionBlobManager = QAction("Blob Manager", self)
        # self.actionBlobManager.triggered.connect(self._open_blob_manager)
        # self.menuProject.addAction(self.actionBlobManager)

        # self.menuProject.addSeparator()

        # ── Export submenu ────────────────────────────────────────────────
        self.menuExport = QMenu("Export", self.menuProject)

        self.actionExportInputsJSON = QAction("Export Inputs as JSON", self)
        self.actionExportInputsJSON.setShortcut(QKeySequence("Ctrl+E"))
        self.actionExportInputsJSON.triggered.connect(self._export_inputs_json)
        self.menuExport.addAction(self.actionExportInputsJSON)

        self.actionExportResultsJSON = QAction("Export Results as JSON", self)
        self.actionExportResultsJSON.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.actionExportResultsJSON.setEnabled(False)
        self.actionExportResultsJSON.triggered.connect(
            self._export_results_json)
        self.menuExport.addAction(self.actionExportResultsJSON)

        self.actionExportAllDataJSON = QAction("Export All Data as JSON", self)
        self.actionExportAllDataJSON.setEnabled(False)
        self.actionExportAllDataJSON.triggered.connect(
            self._export_all_data_json)
        self.menuExport.addAction(self.actionExportAllDataJSON)

        self.menuExport.addSeparator()

        self.actionExportDataSheet = QAction(
            "Data sheet (Excel / ODS), can be re-imported", self)
        self.actionExportDataSheet.triggered.connect(
            lambda: self._export_structure(False))
        self.menuExport.addAction(self.actionExportDataSheet)

        self.actionExportBOQ = QAction("Bill of Quantities (PDF / Excel / ODS)", self)
        self.actionExportBOQ.triggered.connect(
            lambda: self._export_structure(True))
        self.menuExport.addAction(self.actionExportBOQ)

        self.menuExport.addSeparator()

        self.actionExportImportTemplate = QAction(
            "Blank material import template (Excel / ODS)", self)
        self.actionExportImportTemplate.triggered.connect(
            lambda: download_import_template(self))
        self.menuExport.addAction(self.actionExportImportTemplate)

        self.menuProject.addMenu(self.menuExport)

        # ── View menu ─────────────────────────────────────────────────────
        self.menuView = QMenu("&View", self.menubar)

        self.actionToggleSidebar = QAction("Hide Sidebar", self)
        self.actionToggleSidebar.setIcon(make_icon("menu"))
        self.actionToggleSidebar.setShortcut(QKeySequence("Ctrl+B"))
        self.actionToggleSidebar.triggered.connect(self._toggle_sidebar)
        self.menuView.addAction(self.actionToggleSidebar)

        self.menuView.addSeparator()

        self.log_action = QAction("&Logs", self)
        self.log_action.setShortcut(QKeySequence("Ctrl+L"))
        self.menuView.addAction(self.log_action)

        action_notifications = QAction("Notifications", self)
        action_notifications.triggered.connect(lambda: NotificationsPanel.toggle(self))  # again to close
        self.menuView.addAction(action_notifications)

        # ── Help menu ─────────────────────────────────────────────────────
        self.menuHelp = QMenu("&Help", self.menubar)

        action_glossary = QAction("Glossary", self)
        action_glossary.setShortcut(QKeySequence("F1"))
        action_glossary.triggered.connect(lambda: open_glossary(parent=self))
        self.menuHelp.addAction(action_glossary)

        self.menuHelp.addSeparator()

        # Works while a calculation is loading (it runs in its own thread):
        # opens the report window on this session's log.
        action_report = QAction("Report a Problem", self)
        action_report.triggered.connect(self._report_issue)
        self.menuHelp.addAction(action_report)

        # ── Dev menu ──────────────────────────────────────────────────────
        self.menuDev = setup_dev_menu(self, self.menubar)

        # ── Menubar ───────────────────────────────────────────────────────
        home_action = QAction("Home", self)
        home_action.setIcon(make_icon("home"))
        home_action.triggered.connect(self.show_home)

        self.menubar.addAction(home_action)
        self.menubar.addMenu(self.menuFile)
        self.menubar.addMenu(self.menuProject)
        self.menubar.addMenu(self.menuView)
        self.menubar.addMenu(self.menuHelp)
        if self.menuDev:
            self.menubar.addMenu(self.menuDev)

        # ── Sidebar Toggle (Hamburger menu) ───────────────────────────
        self.btn_sidebar_toggle = QPushButton()
        self.btn_sidebar_toggle.setIcon(make_icon("menu"))
        self.btn_sidebar_toggle.setIconSize(QSize(18, 18))
        self.btn_sidebar_toggle.setFixedSize(30, 30)
        self.btn_sidebar_toggle.setToolTip("Toggle Sidebar (Ctrl+B)")
        self.btn_sidebar_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_sidebar_toggle.setObjectName("sidebarToggle")  # see main.qss
        self.btn_sidebar_toggle.clicked.connect(self._toggle_sidebar)
        top_bar_layout.addWidget(
            self.btn_sidebar_toggle, alignment=Qt.AlignmentFlag.AlignVCenter)

        top_bar_layout.addWidget(
            self.menubar, alignment=Qt.AlignmentFlag.AlignCenter)
        top_bar_layout.addStretch()

        self.shortcut_calc_f5 = QShortcut(QKeySequence("F5"), self)
        self.shortcut_calc_f5.activated.connect(self._run_calculate)

        self.shortcut_calc_enter = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.shortcut_calc_enter.activated.connect(self._run_calculate)

        self._frozen = False
        # the project was opened in another window or on another computer
        # (Open anyway): saving stopped here, so this window is read only
        self._taken_over = False
        self._lock_tooltip = "Click to lock this project and prevent accidental edits."
        self.btn_lock = make_icon_btn(
            "lock-open", tooltip=self._lock_tooltip, size=30)
        self.btn_lock.setIcon(make_icon("lock-open", color=get_token("text")))
        self.btn_lock.setFixedSize(30, 30)
        self.btn_lock.setStyleSheet("")  # drop make_icon_btn's style: #lockBtn in main.qss
        self.btn_lock.setObjectName("lockBtn")
        self.btn_lock.setCheckable(True)
        self.btn_lock.installEventFilter(self)
        self.btn_lock.clicked.connect(self._on_lock_toggled)
        top_bar_layout.addWidget(self.btn_lock)

        master_layout.setMenuBar(top_bar)

        # ── Sidebar ───────────────────────────────────────────────────────
        self.sidebar = _SidebarTree()
        self.sidebar.setMinimumWidth(80)

        for header, subheaders in SIDEBAR_TREE.items():
            top_item = QTreeWidgetItem(self.sidebar)
            top_item.setText(0, header)
            if header in _SIDEBAR_ICONS:
                top_item.setIcon(0, make_icon(_SIDEBAR_ICONS[header]))
            for subheader, subitems in subheaders.items():
                sub_item = QTreeWidgetItem(top_item)
                sub_item.setText(0, subheader)
                if subheader in _SIDEBAR_ICONS:
                    sub_item.setIcon(0, make_icon(_SIDEBAR_ICONS[subheader]))
                for subitem in subitems:
                    leaf = QTreeWidgetItem(sub_item)
                    leaf.setText(0, subitem)
                    if subitem in _SIDEBAR_ICONS:
                        leaf.setIcon(0, make_icon(_SIDEBAR_ICONS[subitem]))

        self.sidebar.expandAll()

        # Find out the minimum width of the sidebar
        self.sidebar.resizeColumnToContents(0)
        self.sidebar.header().setStretchLastSection(False)

        min_width = int(
            (self.sidebar.header().sectionSize(0) + _H_PAD + _ACCENT_W) * 0.9)
        self.sidebar.header().setStretchLastSection(True)
        self.sidebar.setMinimumWidth(min_width)

        self.sidebar.itemPressed.connect(self._select_sidebar)

        # ── Content stack ─────────────────────────────────────────────────
        self.content_stack = QStackedWidget()

        self.metadata_page = QLabel()
        self.metadata_page.setAlignment(Qt.AlignCenter)

        self.logs_page = Logs(controller=self.controller)

        self.outputs_page = OutputsPage(controller=self.controller)
        self.outputs_page.navigate_requested.connect(self._navigate_to_page)
        self.outputs_page.calculation_completed.connect(
            self._on_calculation_done)
        self.outputs_page.validate_requested.connect(self._run_calculate)
        if COMPARISON_MODE:
            self.outputs_page.compare_requested.connect(self._on_compare_requested)

        # Page widgets are built lazily on first sidebar click via _get_or_create_widget
        self.widget_map = {"Results": self.outputs_page}
        self._page_names = [
            "General Information", "Bridge Data", "Construction Works Data",
            "Traffic Data", "Financial Data", "Carbon Emissions Data",
            "Maintenance and Repair", "End-of-life", "Demolition",
        ]

        self.content_stack.addWidget(self.outputs_page)
        self.content_stack.addWidget(self.logs_page)

        self.log_action.triggered.connect(
            lambda: self.content_stack.setCurrentWidget(self.logs_page)
        )

        # ── Splitter ──────────────────────────────────────────────────────
        self.splitter = _HoverSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.sidebar)
        self.splitter.setHandleWidth(8)
        self.splitter.addWidget(self.content_stack)
        self.splitter.setSizes([min_width, 880])

        master_layout.addWidget(self.splitter, stretch=1)
        self.main_stack.addWidget(self.project_widget)  # index 1

        self._sidebar_min_w = min_width

        # ── Overlay Drawer for compact screens ───────────────────────────
        self._drawer_width = max(260, min_width + 16)
        self.drawer_overlay = _SidebarDrawerOverlay(
            parent=self.project_widget, on_close=self._close_drawer
        )
        self.drawer_overlay._drawer_width = self._drawer_width

        self._update_sidebar_mode()

    def _get_or_create_widget(self, name: str, on_step=None):
        """Return the page widget for *name*, creating it on first access.
        on_step(tab_name, k, total) is passed to tabbed pages so they can
        report each sub-tab as it is built."""
        if name in self.widget_map:
            return self.widget_map[name]
        if name not in self._page_names:
            return None

        if name == "General Information":
            widget = GeneralInfo(controller=self.controller)
        elif name == "Bridge Data":
            widget = BridgeData(controller=self.controller)
        elif name == "Construction Works Data":
            widget = StructureTabView(controller=self.controller, on_step=on_step)
        elif name == "Traffic Data":
            widget = TrafficData(controller=self.controller)
        elif name == "Financial Data":
            widget = FinancialData(controller=self.controller)
        elif name == "Carbon Emissions Data":
            widget = CarbonEmissionTabView(controller=self.controller, on_step=on_step)
        elif name == "Maintenance and Repair":
            widget = Maintenance(controller=self.controller)
        elif name == "End-of-life":
            widget = EndOfLife(controller=self.controller)
        elif name == "Demolition":
            widget = Demolition(controller=self.controller)
        else:
            return None

        self.widget_map[name] = widget
        self.content_stack.addWidget(widget)

        if name == "Construction Works Data":
            widget.tab_changed.connect(self._sync_sidebar_from_tab)
        elif name == "Carbon Emissions Data":
            widget.tab_changed.connect(self._sync_sidebar_from_tab)

        if self._frozen and hasattr(widget, "freeze"):
            widget.freeze(True)

        return widget

    def _select_sidebar(self, item: QTreeWidgetItem):
        header = item.text(0)
        parent = item.parent()

        # Direct page item - show it
        widget = self._get_or_create_widget(header)
        if widget:
            # If we are navigating AWAY from Construction Works Data or TO it directly,
            # ensure Trash view is reset.
            for w in self.widget_map.values():
                if isinstance(w, StructureTabView):
                    w.reset_view()

            self.content_stack.setCurrentWidget(widget)
            self._close_drawer()
            return

        # Leaf item under a tabbed page - show parent page and select tab
        if parent is not None:
            parent_name = parent.text(0)
            w = self._get_or_create_widget(parent_name)
            if w and hasattr(w, "select_tab"):
                # If this is Structure, reset the trash view before showing the tab
                if isinstance(w, StructureTabView):
                    w.reset_view()

                self.content_stack.setCurrentWidget(w)
                w.select_tab(header)
                self._close_drawer()

    # ── View switching ────────────────────────────────────────────────────────

    def show_home(self, tab: str = None, project_select: str = None):
        self.setWindowTitle("3psLCCA - Home")
        self.home_widget.set_active_project(
            self.project_id if self.has_project_loaded() else None
        )
        self.home_widget.refresh_project_list()
        self.main_stack.setCurrentWidget(self.home_widget)
        self.manager.refresh_all_home_screens()
        if tab == "compare":
            QTimer.singleShot(0, lambda: self.home_widget.open_compare_projects(
                preselect_pid=project_select))

    def show_project_view(self):
        if not self.has_project_loaded():
            return
        if not self._project_ui_ready:
            self._setup_project_ui()
            self._project_ui_ready = True

        display = self.controller.active_display_name or self.project_id
        self.setWindowTitle(f"3psLCCA - {display}")
        self.main_stack.setCurrentWidget(self.project_widget)
        self._update_sidebar_mode()

        # ── Auto-Results Logic ──────────────────────────────────────────
        # If project was previously analyzed and locked (fit for comparison),
        # land directly on the Outputs page and compile results in real-time.
        # This only runs on the INITIAL load, not when returning from Home tab.
        if self._needs_initial_landing:
            self._needs_initial_landing = False
            is_locked_on_disk = False
            try:
                info = SafeChunkEngine.get_project_info(self.project_id)
                if COMPARISON_MODE and info and info.get("user_meta", {}).get("fit_for_comparison"):
                    is_locked_on_disk = True
            except:
                pass

            if is_locked_on_disk:
                self.btn_lock.setChecked(True)
                self._on_lock_toggled(True)
                for name in self._page_names:
                    self._get_or_create_widget(name)
                self.outputs_page.register_pages(self.widget_map)
                self.content_stack.setCurrentWidget(self.outputs_page)
                self.outputs_page.run_calculation(save_cache=False)
                items = self.sidebar.findItems("Results", Qt.MatchExactly)
                if items:
                    self.sidebar.setCurrentItem(items[0])
            else:
                self.content_stack.setCurrentWidget(
                    self._get_or_create_widget("General Information"))
                items = self.sidebar.findItems(
                    "General Information", Qt.MatchExactly)
                if items:
                    self.sidebar.setCurrentItem(items[0])

    def _lost_data_resolved(self) -> bool:
        """True when no chunk is lost. Otherwise a dialog says which data could
        not be read: Open anyway (only General Information lost) or Start empty
        (deletes the other damaged chunks) open the project (True); Close project
        goes Home, where a snackbar says why (False). General Information is
        never deleted: its readers fall back (common_requested_data), so the
        pages work without it, and its files stay in case another program only
        held them."""
        lost = self.controller.lost_chunks(PROJECT_CHUNKS)
        others = [name for name in lost if name != "general_info"]
        if not lost or (not others and self._opened_anyway == self.project_id):
            return True  # Open anyway keeps the files: don't ask again for this project
        locked_hint = ("If another program (antivirus, a sync client) holds the "
                       "project files, close it and open the project again.")
        fallback = ("uses the country from Bridge Data, its currency and metric units, "
                    "so the pages still work; check General Information before you "
                    "rely on the results.")
        if not others:
            reason = (f"General Information of this project could not be read "
                      f"({FaultCode.CHUNK_LOST}: general_info).")
            informative = f"Open anyway {fallback} {locked_hint}"
            button = "Open anyway"
        else:
            reason = (f"Saved data of this project could not be read "
                      f"({FaultCode.CHUNK_LOST}: {', '.join(lost)}). The project can't "
                      f"open on it: its pages need that data, and saving them would "
                      f"write over the damaged files.")
            informative = ("Start empty deletes only the damaged data, for good; the rest "
                           "of the project stays.")
            if "general_info" in lost:
                informative += f" General Information is kept: the project {fallback}"
            informative += f" {locked_hint} Close the project first."
            button = "Start empty"
        box = QMessageBox(QMessageBox.Critical, "Project data could not be read",
                          reason, parent=self)
        box.setInformativeText(informative)
        start = box.addButton(
            button, QMessageBox.AcceptRole if not others else QMessageBox.DestructiveRole)
        box.addButton("Close project", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is start and all(
                self.controller.delete_chunk(name)["status"] is not ChunkStatus.FAILED
                for name in others):
            self._opened_anyway = self.project_id
            return True
        home = self._close_project()  # a failed delete was reported by the engine
        Snackbar.show_message(home, f"Project closed: {reason}", timeout_ms=0, kind="error")
        return False

    def preload_all(self, on_complete, on_progress=None):
        """Setup project UI if needed, then build every page widget one per
        event-loop tick (non-blocking), then call on_complete.
        on_progress(name, index, total) is called just before each page is built."""
        if not self._lost_data_resolved():
            # the project was closed: take the "Opening" spinner off the cards
            for win in self.manager.windows:
                win.home_widget.clear_card_loading()
            return
        if not self._project_ui_ready:
            self._setup_project_ui()
            self._project_ui_ready = True
        _order = [
            "General Information",
            "Construction Works Data", "Carbon Emissions Data",
            "Bridge Data", "Traffic Data", "Financial Data",
            "Maintenance and Repair", "End-of-life", "Demolition",
        ]
        QTimer.singleShot(
            0, lambda: self._do_preload(_order, 0, on_complete, on_progress))

    def _do_preload(self, order, index, on_complete, on_progress=None):
        """Build one unbuilt widget, yield to event loop, then continue."""
        if getattr(self, "_flushed", False):
            # The window was closed while the project was still opening:
            # stop building pages for it and take the "Opening" spinner off
            # the Home cards (on_complete, which normally does that, would
            # touch this closed window).
            for win in self.manager.windows:
                if win is not self:
                    win.home_widget.clear_card_loading()
            return
        while index < len(order):
            name = order[index]
            index += 1
            if name not in self.widget_map:
                step = None
                if on_progress:
                    on_progress(name, index, len(order))
                    # Tabbed pages report each sub-tab: (tab_name, k, total)
                    step = (lambda sub, k, m, nm=name, i=index:
                            on_progress(nm, i, len(order), (sub, k, m)))
                t0 = time.perf_counter()
                self._get_or_create_widget(name, on_step=step)
                if DEV_MODE:
                    sys.__stderr__.write(
                        f"[TIMING] build page {name:<26} {time.perf_counter() - t0:6.2f} s\n")
                    sys.__stderr__.flush()
                QTimer.singleShot(
                    0, lambda i=index: self._do_preload(order, i, on_complete, on_progress))
                return
        on_complete()

    def has_project_loaded(self):
        return self.project_id is not None

    # ── Calculate ─────────────────────────────────────────────────────────────

    def eventFilter(self, obj, event):
        if obj is self.btn_lock:
            if event.type() == QEvent.Type.Enter:
                pos = self.btn_lock.mapToGlobal(
                    QPoint(self.btn_lock.width() // 2,
                           self.btn_lock.height() + 4)
                )
                QToolTip.showText(pos, self._lock_tooltip, None, QRect(), 3000)
            elif event.type() == QEvent.Type.Leave:
                QToolTip.hideText()
        return super().eventFilter(obj, event)

    def _on_calculation_done(self):
        """Auto-lock the project after a successful calculation."""
        self.btn_lock.setChecked(True)
        self._on_lock_toggled(True)
        self.actionExportResultsJSON.setEnabled(True)
        self.actionExportAllDataJSON.setEnabled(True)

    def _refresh_lock_btn(self):
        if not self._project_ui_ready:
            return
        self.btn_lock.setIcon(
            make_icon("lock", color=get_token("base")) if self._frozen
            else make_icon("lock-open", color=get_token("text"))
        )
        if hasattr(self, "btn_sidebar_toggle"):
            self.btn_sidebar_toggle.setIcon(make_icon("menu"))

    def _open_drawer(self):
        if not hasattr(self, "drawer_overlay") or not hasattr(self, "splitter"):
            return
        if self.sidebar.parent() != self.drawer_overlay.drawer_widget:
            self.sidebar.setMinimumWidth(80)
            self.drawer_overlay.attach_sidebar(self.sidebar)
        self.drawer_overlay.sync_geometry(self.splitter.geometry())
        self.drawer_overlay.show()
        self.drawer_overlay.raise_()
        if hasattr(self, "btn_sidebar_toggle"):
            self.btn_sidebar_toggle.setToolTip("Hide Sidebar (Ctrl+B)")
        if hasattr(self, "actionToggleSidebar"):
            self.actionToggleSidebar.setText("Hide Sidebar")

    def _close_drawer(self):
        if hasattr(self, "drawer_overlay") and self.drawer_overlay.isVisible():
            self.drawer_overlay.hide()
            if hasattr(self, "btn_sidebar_toggle"):
                self.btn_sidebar_toggle.setToolTip("Show Sidebar (Ctrl+B)")
            if hasattr(self, "actionToggleSidebar"):
                self.actionToggleSidebar.setText("Show Sidebar")

    def _update_sidebar_mode(self):
        """Sync sidebar between Desktop (splitter) and Compact (overlay drawer)."""
        if not hasattr(self, "sidebar") or not hasattr(self, "splitter") or not hasattr(self, "drawer_overlay"):
            return
        if hasattr(self, "project_widget") and self.main_stack.currentWidget() != self.project_widget:
            return

        is_large = self.width() >= _LARGE_SCREEN_WIDTH

        if is_large:
            # Desktop mode: sidebar lives in splitter
            self.drawer_overlay.hide()
            if self.sidebar.parent() != self.splitter:
                min_w = getattr(self, "_sidebar_min_w", 220)
                self.sidebar.setMinimumWidth(min_w)
                self.sidebar.setParent(None)
                self.splitter.insertWidget(0, self.sidebar)
                self.sidebar.show()
                total_w = self.splitter.width()
                self.splitter.setSizes([min_w, max(100, total_w - min_w)])
            self.btn_sidebar_toggle.setVisible(False)
            if hasattr(self, "actionToggleSidebar"):
                self.actionToggleSidebar.setText("Hide Sidebar" if not self.sidebar.isHidden() else "Show Sidebar")
        else:
            # Compact mode: sidebar lives in drawer overlay; content stack takes 100% of splitter
            if self.sidebar.parent() != self.drawer_overlay.drawer_widget:
                self.sidebar.setMinimumWidth(80)
                self.drawer_overlay.attach_sidebar(self.sidebar)
                self.drawer_overlay.hide()
            self.btn_sidebar_toggle.setVisible(True)
            if self.drawer_overlay.isVisible():
                self.drawer_overlay.sync_geometry(self.splitter.geometry())
                self.drawer_overlay.raise_()
            if hasattr(self, "actionToggleSidebar"):
                self.actionToggleSidebar.setText("Hide Sidebar" if self.drawer_overlay.isVisible() else "Show Sidebar")

    def _toggle_sidebar(self):
        """Toggle sidebar visibility: splitter collapse on wide screens, drawer on compact screens."""
        if not hasattr(self, "sidebar") or not hasattr(self, "splitter"):
            return
        if hasattr(self, "project_widget") and self.main_stack.currentWidget() != self.project_widget:
            return

        is_large = self.width() >= _LARGE_SCREEN_WIDTH

        if is_large:
            # Desktop mode: toggle sidebar inside splitter
            is_vis = not self.sidebar.isHidden()
            if is_vis:
                cur_w = self.sidebar.width()
                if cur_w > 50:
                    self._saved_sidebar_size = cur_w
                self.sidebar.setVisible(False)
                if hasattr(self, "actionToggleSidebar"):
                    self.actionToggleSidebar.setText("Show Sidebar")
            else:
                self.sidebar.setVisible(True)
                if hasattr(self, "actionToggleSidebar"):
                    self.actionToggleSidebar.setText("Hide Sidebar")
                min_w = getattr(self, "_saved_sidebar_size", None) or getattr(self, "_sidebar_min_w", 220)
                total_w = self.splitter.width()
                self.splitter.setSizes([min_w, max(100, total_w - min_w)])
        else:
            # Compact mode: toggle floating drawer overlay
            if not hasattr(self, "drawer_overlay"):
                return
            if self.drawer_overlay.isVisible():
                self._close_drawer()
            else:
                self._open_drawer()

    def _on_lock_toggled(self, checked: bool, confirm: bool = True):
        if not checked:
            if self.outputs_page._has_results and confirm:
                reply = QMessageBox.warning(
                    self,
                    "Unlock Project",
                    "Unlocking will clear the current results. Your inputs are kept; run Calculate again after editing.\n\nContinue?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    self.btn_lock.blockSignals(True)
                    self.btn_lock.setChecked(True)
                    self.btn_lock.blockSignals(False)
                    return
            # Always clear, even with no results on screen: the recalculation on open may
            # still be running or may have failed, and fit_for_comparison must go False or
            # the project reopens locked on Results
            self.outputs_page.reset_for_edit()
            self.actionExportResultsJSON.setEnabled(False)
            self.actionExportAllDataJSON.setEnabled(False)

        self._frozen = checked
        self.btn_lock.setIcon(
            make_icon("lock", color=get_token("base")) if checked
            else make_icon("lock-open", color=get_token("text"))
        )
        self._lock_tooltip = (
            "This project is locked.\nClick here to unlock and enable editing."
            if checked else
            "Click to lock this project and prevent accidental edits."
        )
        self.btn_lock.setToolTip(self._lock_tooltip)
        set_lock_tooltip_target(self.btn_lock if checked else None)
        for page in self.widget_map.values():
            if hasattr(page, "freeze"):
                page.freeze(checked)

    def _unlock_for_restore(self):
        # a restore replaces the inputs: unlock (clears the results); its confirm already said so
        self.btn_lock.setChecked(False)
        self._on_lock_toggled(False, confirm=False)

    def _run_calculate(self):
        # Ensure all pages exist - needed for full validation and calculation
        for name in self._page_names:
            self._get_or_create_widget(name)
        self.outputs_page.register_pages(self.widget_map)
        self.outputs_page.run_validation()
        self.content_stack.setCurrentWidget(self.outputs_page)
        items = self.sidebar.findItems("Results", Qt.MatchExactly)
        if items:
            self.sidebar.setCurrentItem(items[0])

    def _sync_sidebar_from_tab(self, tab_name: str):
        """Highlight the sidebar item matching the active tab (no content switch)."""
        items = self.sidebar.findItems(
            tab_name, Qt.MatchExactly | Qt.MatchRecursive)
        if items:
            self.sidebar.setCurrentItem(items[0])

    def _navigate_to_page(self, page_name: str):
        """Navigate sidebar + content stack to a named page or 'Parent — Tab'."""
        parent, _, target = page_name.partition(" — ")
        flags = Qt.MatchExactly | Qt.MatchRecursive
        # a target with no sidebar item (e.g. "Trash") opens its page
        items = (target and self.sidebar.findItems(target, flags)) \
            or self.sidebar.findItems(parent, flags)
        if items:
            self.sidebar.setCurrentItem(items[0])
            self._select_sidebar(items[0])
        else:
            widget = self._get_or_create_widget(parent)
            if widget:
                self.content_stack.setCurrentWidget(widget)
        page = self.widget_map.get(parent)
        if target and hasattr(page, "open_fix"):
            page.open_fix(target)

    def _on_compare_requested(self, project_id: str):
        if not COMPARISON_MODE:
            return
        if self.controller.engine and self.controller.engine.is_active():
            self.controller.close_project()
        self.project_id = None

        new_win = self.manager._create_window()
        new_win.show_home(tab="compare", project_select=project_id)
        new_win.show()
        new_win.activateWindow()
        self.close()

    # ── Controller signals ────────────────────────────────────────────────────

    def _on_project_loaded(self):
        if not self.controller.active_project_id:
            return
        self.project_id = self.controller.active_project_id
        if self._project_ui_ready and not self._lost_data_resolved():
            return  # a restore left data lost (at open, preload_all checks)
        self._needs_initial_landing = True
        display = self.controller.active_display_name or self.project_id
        self.setWindowTitle(f"3psLCCA - {display}")
        self.save_lbl.setText("All changes saved")  # nothing saved yet this session

    def _on_saved(self):
        # the time is shown only, never stored: it is this session's last save
        self.save_lbl.setText(f"All changes saved at {time.strftime('%H:%M:%S')}")

    def _on_dirty_changed(self, dirty: bool):
        if dirty:
            self.save_lbl.setText("Unsaved changes…")
        else:
            self._on_saved()

    def _on_fault(self, fault):
        if fault.code == FaultCode.PROJECT_TAKEN_OVER:
            self._on_taken_over(fault)  # not a bug: nothing to report
            return
        if fault.level == FaultLevel.WARNING:
            # data came back (a backup, unconfirmed): not a bug, nothing to
            # report; the engine already wrote it to the session log
            Snackbar.show_message(self, f"Warning: {fault}", kind="warning")
            return
        # numbered in the session log, red snackbar asking to report it (error_handler)
        error_handler.record(str(fault), source="SafeChunkEngine", parent=self)

    def _on_taken_over(self, fault):
        """Another window or computer took the project (Open anyway): the
        engine saves nothing more here, so this window closes the project and
        the home screen says why, until the user closes the message."""
        if self._taken_over or getattr(self, "_flushed", False):
            return  # once; not while this window is already closing
        self._taken_over = True
        home = self._close_project()
        Snackbar.show_message(home, str(fault), timeout_ms=0, kind="error")

    def _show_closing_status(self):
        # Status only - the save itself still happens inside the normal
        # teardown order below (flush disconnects signals first).
        if self.isVisible() and self.controller.engine:
            self.status_bar.showMessage("Saving project…")
            self.status_bar.repaint()  # main thread blocks next

    def _close_project(self):
        self._show_closing_status()
        if FLUSH_MODE:
            if DEV_MODE:
                SysTracker.instance().snapshot(
                    f"_close_project [{self.project_id}]")
            flush_project_window(self)
        else:
            if self.controller.engine and self.controller.engine.is_active():
                self.controller.close_project()
        self.project_id = None

        new_win = self.manager._create_window()
        new_win.show_home()
        new_win.show()
        new_win.activateWindow()
        self.close()
        return new_win

    def _save_now(self):
        if self.controller.engine and self.controller.engine.is_active():
            self.controller.engine.force_sync()
            self.status_bar.showMessage("Saved.", 3000)

    def _rename_project(self):
        if not self.controller.engine or not self.controller.engine.is_active():
            return
        current = self.controller.active_display_name or self.project_id
        new_name, ok = QInputDialog.getText(
            self, "Rename Project", "New name:", text=current
        )
        new_name = new_name.strip()
        if not ok or not new_name or new_name == current:
            return
        self.controller.engine.rename(new_name)
        self.controller.active_display_name = new_name
        self.setWindowTitle(f"3psLCCA - {new_name}")
        self.manager.refresh_all_home_screens()

    def _export_project(self):
        if not self.controller.engine or not self.controller.engine.is_active():
            return
        display = self.controller.active_display_name or self.project_id

        def write(dest, _filter):
            zip_name = self.controller.engine.create_checkpoint(
                label="export", notes="Exported from 3psLCCA", include_blobs=True
            )
            if not zip_name:
                raise OSError("Could not create export archive.")
            shutil.copy2(str(self.controller.engine.checkpoint_manual / zip_name), dest)

        # folder: opening a .3ps could start the app again
        export_file(self, "Export Project", f"{display}.3ps", "3ps Archive (*.3ps)", write,
                    folder=True)

    def _export_structure(self, boq: bool):
        """Run the Construction Works export (same as the Export button on that page)."""
        page = self._get_or_create_widget("Construction Works Data")
        if page is not None:
            page._download_excel(boq)

    def _open_wpi_editor(self):
        """Open the WPI profile editor (same as Traffic Data's ••• menu)."""
        page = self._get_or_create_widget("Traffic Data")
        if page is not None:
            page._wpi_selector.open_editor()

    def _export_inputs_json(self):
        for name in self._page_names:
            self._get_or_create_widget(name)
        display = self.controller.active_display_name or self.project_id or "project"
        export_file(self, "Export Inputs as JSON", f"{display}_inputs.json", "JSON Files (*.json)",
                    lambda dest, _f: export_inputs_json(self.widget_map, dest, project_name=display))

    def _export_results_json(self):
        export_data = self.outputs_page.get_export_data()
        if not export_data:
            QMessageBox.warning(self, "No Results", "Run the analysis first.")
            return
        display = self.controller.active_display_name or self.project_id or "project"
        export_file(self, "Export Results as JSON", f"{display}_results.json", "JSON Files (*.json)",
                    lambda dest, _f: export_results_json(export_data, dest, project_name=display))

    def _export_all_data_json(self):
        export_data = self.outputs_page.get_export_data()
        if not export_data:
            QMessageBox.warning(self, "No Results", "Run the analysis first.")
            return
        display = self.controller.active_display_name or self.project_id or "project"
        export_file(self, "Export All Data as JSON", f"{display}_all_data.json", "JSON Files (*.json)",
                    lambda dest, _f: export_all_data_json(export_data, dest, project_name=display))

    def _report_issue(self):
        if not report_running_session():
            QMessageBox.information(
                self, "Report a Problem",
                "The report window could not be opened.\n"
                "Please email contact-osdag@fossee.in and describe the problem.")

    def _show_project_info(self):
        if not self.project_id:
            return
        info = SafeChunkEngine.get_project_info(self.project_id)
        if not info:
            return
        # Overlay live data from running engine
        report = self.controller.get_health_report()
        if report:
            info["pending_syncs"] = report.get("pending_syncs", 0)
            info["wal_exists"] = report.get("wal_exists", False)

        dlg = QDialog(self)
        dlg.setWindowTitle(
            f"Project Info - {info.get('display_name', self.project_id)}")
        dlg.setMinimumWidth(450)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        rows = [
            ("Project ID",       info.get("project_id", "")),
            ("Display Name",     info.get("display_name", "")),
            ("Status",           info.get("status", "").capitalize()),
            ("Created",          info.get("created_at", "-")),
            ("Last Modified",    info.get("last_modified", "-")),
            ("Chunks",           str(info.get("chunk_count", 0))),
            ("Checkpoints",      str(info.get("checkpoint_count", 0))),
            ("Last Checkpoint",  info.get("last_checkpoint_date") or "-"),
            ("Size",             f"{info.get('size_kb', 0)} KB"),
            ("Engine Version",   info.get("engine_version", "-")),
            ("Pending Syncs",    str(info.get("pending_syncs", 0))),
            ("WAL Active",       "Yes" if info.get("wal_exists") else "No"),
        ]
        for label, value in rows:
            lbl = QLabel(value)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            form.addRow(f"{label}:", lbl)

        # Storage Path (last row, multi-line): breakable() lets the path wrap
        # (it has no spaces); not selectable, since a selection would copy the
        # zero-width spaces: Copy All copies the path as it is
        project_path = info.get("project_path", "-")
        path_lbl = QLabel(breakable(project_path))
        path_lbl.setWordWrap(True)
        form.addRow("Storage Location:", path_lbl)

        layout.addLayout(form)

        btn_box = QHBoxLayout()
        btn_box.addStretch()

        def copy_all_info():
            try:
                text = f"Project Info: {info.get('display_name', self.project_id)}\n"
                text += "=" * 40 + "\n"
                for label, value in rows:
                    text += f"{label}: {value}\n"
                text += f"Storage Location: {project_path}\n"
                QApplication.clipboard().setText(text)
                copy_btn.setText("Copied!")
            except Exception:
                copy_btn.setText("Failed!")

            # Reset text after 2 seconds
            QTimer.singleShot(2000, lambda: copy_btn.setText("Copy All"))

        copy_btn = QPushButton("Copy All")
        copy_btn.setMinimumWidth(80)
        copy_btn.clicked.connect(copy_all_info)
        btn_box.addWidget(copy_btn)

        def open_folder():
            if not open_path(project_path):
                open_btn.setText("Failed!")
                QTimer.singleShot(2000, lambda: open_btn.setText("Open Folder"))

        open_btn = QPushButton("Open Folder")
        open_btn.setMinimumWidth(80)
        open_btn.clicked.connect(open_folder)
        btn_box.addWidget(open_btn)

        close_btn = QPushButton("Close")
        close_btn.setMinimumWidth(80)
        close_btn.clicked.connect(dlg.accept)
        btn_box.addWidget(close_btn)
        layout.addLayout(btn_box)

        dlg.exec()

    def _open_save_checkpoint_dialog(self):
        if not self.controller.engine or not self.controller.engine.is_active():
            return
        dlg = SaveCheckpointDialog(self.controller, parent=self)
        dlg.exec()

    def _open_checkpoint_manager_dialog(self):
        if not self.controller.engine or not self.controller.engine.is_active():
            return
        dlg = CheckpointManagerDialog(self.controller, parent=self)
        dlg.exec()

    def _recover_manifest(self):
        if not self.controller.engine or not self.controller.engine.is_active():
            return
        answer = QMessageBox.warning(
            self, "Recover Manifest",
            "Use this only when the app says manifest.json is missing or damaged.\n\n"
            f"{RECOVER_WARNING}\n\nRecord the files as they are now?",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes:
            return
        report = self.controller.recover_manifest()
        if not report.get("ok"):
            QMessageBox.critical(self, "Recover Manifest",
                                 f"The manifest was not rebuilt: {report.get('error')}.")
            return
        lines = [f"Recorded {len(report['chunks'])} chunk(s)."]
        if report["restored"]:
            lines.append(f"Restored from a backup (may be old): {', '.join(report['restored'])}.")
        if report["unreadable"]:
            lines.append(f"No copy can be read: {', '.join(report['unreadable'])}.")
        if report["missing_since_checkpoint"]:
            lines.append(
                f"In checkpoint {report['checkpoint']} but gone now (may be lost; "
                f"restore that checkpoint to get them back): "
                f"{', '.join(report['missing_since_checkpoint'])}.")
        lines.append(RECOVER_WARNING)
        QMessageBox.warning(self, "Recover Manifest", "\n\n".join(lines))

    def _open_blob_manager(self):
        if not self.controller.engine or not self.controller.engine.is_active():
            return
        dlg = BlobManagerDialog(self.controller, parent=self)
        dlg.exec()

    # ── Events ────────────────────────────────────────────────────────────────

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_sidebar_mode()

    def closeEvent(self, event):
        self._show_closing_status()
        if FLUSH_MODE:
            if DEV_MODE:
                SysTracker.instance().snapshot(
                    f"closeEvent [{self.project_id}]")
            flush_project_window(self)
        else:
            if self.controller.engine:
                self.controller.close_project()
        self.project_id = None
        self.manager.remove_window(self)
        self.manager.refresh_all_home_screens()
        event.accept()
